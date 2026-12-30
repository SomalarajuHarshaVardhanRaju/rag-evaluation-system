"""
Module 18 & 19: Production-Ready FastAPI RAG Service with Full Observability.

Reuses the existing optimized RAG modules without creating a second database:
- src/rag_pipeline.py -> shared Gemini LLM, prompt, extract_text, format_sources
- src/retriever.py    -> Hybrid Search (Dense + BM25 + RRF) + local reranking
- src/vector_store.py -> persistent ChromaDB (`employee_handbook` collection)
- src/tracing.py      -> OpenTelemetry end-to-end lifecycle spans
- src/cost_analytics.py -> token usage tracking & configurable cost calculation
- src/observability_db.py -> persistent SQLite analytics store
- src/metrics.py      -> Prometheus-compatible metrics exposition (`GET /metrics`)

Endpoints:
- GET  /health           (public liveness probe)
- GET  /ready            (public readiness probe)
- GET  /metrics          (public Prometheus metrics endpoint)
- POST /api/v1/query     (API-key protected, rate-limited single-turn RAG)
- POST /api/v1/chat      (API-key protected, rate-limited conversational RAG)
- POST /api/v1/feedback  (API-key protected, rate-limited feedback intake)
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

from src import rag_pipeline
from src.api_auth import is_auth_configured, require_api_key
from src.api_logging import (
    configure_api_logging,
    get_request_id,
    log_event,
    set_request_id,
)
from src.api_models import (
    ChatMessage,
    ChatRequest,
    ErrorResponse,
    EvaluationSummaryResponse,
    FeedbackRequest,
    FeedbackResponse,
    HealthResponse,
    QueryRequest,
    RAGResponse,
    ReadinessResponse,
    SourceItem,
    TokenUsage,
)
from src.llm_resilience import (
    CircuitBreakerOpenError,
    invoke_llm_with_resilience,
)
from src.prompt_security import DEFENSIVE_SYSTEM_RULES, build_untrusted_context
from src.cost_analytics import (
    CostRecord,
    TokenUsageRecord,
    calculate_cost,
    merge_token_records,
    record_token_usage,
)
from src.metrics import (
    record_cost_metric,
    record_http_metric,
    record_stage_latency,
    record_token_metrics,
    refresh_summary_gauges,
    render_prometheus_metrics,
)
from src.observability_config import get_observability_settings
from src.observability_db import get_observability_db
from src.retriever import HybridRerankRetriever, get_retriever
from src.tracing import (
    RequestTraceCollector,
    get_trace_collector,
    instrument_fastapi_app,
    redact_sensitive_text,
    set_trace_collector,
)
from src.vector_store import CHROMA_PATH, COLLECTION_NAME, get_collection_stats

SERVICE_NAME = "rag-evaluation-api"
SERVICE_VERSION = "1.0.0"

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_OBSERVED_ENDPOINTS = frozenset({"/api/v1/query", "/api/v1/chat", "/api/v1/feedback"})

logger = configure_api_logging()


def _active_model_name() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"


# --------------------------------------------------
# RATE LIMITER (CONFIGURABLE SLIDING WINDOW)
# --------------------------------------------------

class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by hashed identity."""

    def __init__(self, max_requests: int = 60, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def configure(self, max_requests: int, window_seconds: int) -> None:
        with self._lock:
            self.max_requests = max_requests
            self.window_seconds = window_seconds

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def check(self, client_key: str) -> Tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            bucket = self._hits[client_key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self.max_requests:
                oldest = bucket[0]
                retry_after = max(1, int((oldest + self.window_seconds) - now) + 1)
                return False, retry_after

            bucket.append(now)
            return True, 0


def _read_rate_limit_config() -> Tuple[int, int]:
    try:
        max_req = int(os.getenv("RATE_LIMIT_REQUESTS", "60"))
    except ValueError:
        max_req = 60
    try:
        window_sec = int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))
    except ValueError:
        window_sec = 60
    return max(1, max_req), max(1, window_sec)


rate_limiter = SlidingWindowRateLimiter(*_read_rate_limit_config())


async def enforce_rate_limit(
    request: Request,
    x_api_key: Optional[str] = None,
) -> str:
    """Authenticate request (recording an `authentication` span) and enforce rate limits."""
    collector = get_trace_collector()
    auth_start = time.perf_counter()

    try:
        client_identity = await require_api_key(
            x_api_key=request.headers.get("X-API-Key"),
            authorization=request.headers.get("Authorization"),
        )
    except HTTPException as exc:
        if collector is not None:
            collector.record_completed_span(
                "authentication",
                duration_ms=(time.perf_counter() - auth_start) * 1000.0,
                status="ERROR",
                error_details=f"HTTP {exc.status_code}: {exc.detail}",
            )
        raise

    if collector is not None:
        collector.record_completed_span(
            "authentication",
            duration_ms=(time.perf_counter() - auth_start) * 1000.0,
            status="OK",
        )

    max_req, window_sec = _read_rate_limit_config()
    rate_limiter.configure(max_requests=max_req, window_seconds=window_sec)

    allowed, retry_after = rate_limiter.check(client_identity)
    if not allowed:
        log_event(
            logger,
            logging.WARNING,
            "rate_limit_exceeded",
            client_id=client_identity,
            max_requests=max_req,
            window_seconds=window_sec,
            retry_after_seconds=retry_after,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Rate limit exceeded ({max_req} requests per {window_sec}s). "
                f"Retry after {retry_after}s."
            ),
            headers={"Retry-After": str(retry_after)},
        )

    return client_identity


# --------------------------------------------------
# HELPER FUNCTIONS
# --------------------------------------------------

def _to_api_token_usage(record: Optional[TokenUsageRecord]) -> Optional[TokenUsage]:
    if record is None:
        return None
    return TokenUsage(
        input_tokens=record.input_tokens,
        output_tokens=record.output_tokens,
        total_tokens=record.total_tokens,
    )


def _documents_to_source_items(documents: List[Document]) -> List[SourceItem]:
    items: List[SourceItem] = []
    for doc in documents:
        meta = doc.metadata or {}
        source_path = str(meta.get("source_file") or meta.get("source") or "Unknown document")
        document_name = os.path.basename(source_path)

        raw_page = meta.get("page_number")
        if raw_page is None:
            raw_zero_based = meta.get("page", 0)
            try:
                page_num = int(raw_zero_based) + 1
            except (TypeError, ValueError):
                page_num = 1
        else:
            try:
                page_num = int(raw_page)
            except (TypeError, ValueError):
                page_num = 1

        snippet = (doc.page_content or "").strip()
        if len(snippet) > 400:
            snippet = snippet[:397].rstrip() + "..."

        items.append(
            SourceItem(
                document=document_name,
                page=page_num,
                section=str(meta.get("section", "Unknown")),
                chunk_type=str(meta["chunk_type"]) if meta.get("chunk_type") else None,
                snippet=snippet,
                rerank_score=meta.get("rerank_score"),
                rrf_score=meta.get("rrf_score"),
                dense_score=meta.get("dense_score"),
                bm25_score=meta.get("bm25_score"),
            )
        )
    return items


def _format_chat_history(history: List[ChatMessage], max_turns: int = 8) -> str:
    recent = history[-max_turns:]
    lines: List[str] = []
    for message in recent:
        prefix = "User" if message.role == "user" else "Assistant"
        lines.append(f"{prefix}: {message.content}")
    return "\n".join(lines)


def _contextualize_query(
    question: str,
    chat_history: str,
    model_name: str,
) -> Tuple[str, Optional[TokenUsageRecord], float]:
    """Rewrite a follow-up question into a standalone query when history exists."""
    if not chat_history.strip():
        return question, None, 0.0

    contextualize_prompt = ChatPromptTemplate.from_template(
        """
You are a query contextualization assistant.

Rewrite the latest user question as a standalone question using the conversation history.
Rules:
- Resolve pronouns and references using history.
- Preserve the user's original intent.
- Do not answer the question or add unrelated facts.
- Return only the rewritten standalone question.

Conversation History:
{chat_history}

Latest Question:
{question}

Standalone Question:
"""
    )

    formatted = contextualize_prompt.invoke(
        {
            "chat_history": chat_history,
            "question": question,
        }
    )
    input_text = f"{chat_history}\n{question}"

    started = time.perf_counter()
    response = invoke_llm_with_resilience(
        lambda: rag_pipeline.llm.invoke(formatted),
        operation="chat_query_contextualization",
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    rewritten = rag_pipeline.extract_text(response)
    token_rec = record_token_usage(
        response=response,
        input_text=input_text,
        output_text=rewritten,
        model=model_name,
        provider="google",
    )
    return (rewritten or question), token_rec, elapsed_ms


def _run_traced_retrieval(
    query: str,
    top_k: int,
    use_hybrid: bool,
    use_reranker: bool,
    collector: Optional[RequestTraceCollector],
) -> Tuple[List[Document], float, float]:
    """Execute retrieval with separate `hybrid_retrieval` and `reranking` spans."""
    retriever = get_retriever(
        k=top_k,
        collection_name=COLLECTION_NAME,
        use_hybrid=use_hybrid,
        use_reranker=use_reranker,
    )

    if isinstance(retriever, HybridRerankRetriever):
        retrieval_start = time.perf_counter()
        documents, timings = retriever.retrieve_with_timings(query)
        retrieval_ms = timings.get("retrieval_latency_ms", 0.0)
        rerank_ms = timings.get("reranking_latency_ms", 0.0)
        if collector is not None:
            collector.record_completed_span(
                "hybrid_retrieval",
                duration_ms=retrieval_ms,
                status="OK",
            )
            collector.record_completed_span(
                "reranking",
                duration_ms=rerank_ms,
                status="OK",
            )
        _ = retrieval_start
        return documents, round(retrieval_ms, 2), round(rerank_ms, 2)

    # Fallback path for dense-only retriever or mocked retrievers in tests
    if collector is not None:
        with collector.span("hybrid_retrieval", {"rag.top_k": top_k}):
            t0 = time.perf_counter()
            documents = retriever.invoke(query)
            retrieval_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        collector.record_completed_span("reranking", duration_ms=0.0, status="OK")
        return documents, retrieval_ms, 0.0

    t0 = time.perf_counter()
    documents = retriever.invoke(query)
    return documents, round((time.perf_counter() - t0) * 1000.0, 2), 0.0


def _persist_observation_safe(
    *,
    request: Request,
    status_code: int,
    total_latency_ms: float,
    error_type: Optional[str] = None,
    error_summary: Optional[str] = None,
) -> None:
    """Persist telemetry to SQLite and update Prometheus metrics without failing requests."""
    settings = get_observability_settings()
    endpoint = request.url.path
    method = request.method
    collector = get_trace_collector()
    obs_meta: Dict[str, Any] = getattr(request.state, "obs_meta", {})

    if settings.prometheus_enabled and endpoint != "/metrics":
        record_http_metric(
            endpoint=endpoint,
            method=method,
            status_code=status_code,
            latency_ms=total_latency_ms,
            error_type=error_type,
        )
        if endpoint in _OBSERVED_ENDPOINTS:
            record_stage_latency("retrieval", obs_meta.get("retrieval_latency_ms"))
            record_stage_latency("reranking", obs_meta.get("reranking_latency_ms"))
            record_stage_latency("context_building", obs_meta.get("context_latency_ms"))
            record_stage_latency("llm_generation", obs_meta.get("llm_latency_ms"))
            record_stage_latency("total", total_latency_ms)

        token_rec: Optional[TokenUsageRecord] = obs_meta.get("token_record")
        if token_rec is not None:
            record_token_metrics(
                model=token_rec.model,
                input_tokens=token_rec.input_tokens,
                output_tokens=token_rec.output_tokens,
                token_source=token_rec.token_source,
            )

        cost_rec: Optional[CostRecord] = obs_meta.get("cost_record")
        if cost_rec is not None and cost_rec.pricing_configured:
            record_cost_metric(cost_rec.model, cost_rec.total_cost_usd)

    if not settings.observability_enabled or endpoint not in _OBSERVED_ENDPOINTS:
        return

    request_id = getattr(request.state, "request_id", None) or str(uuid.uuid4())
    trace_id = collector.trace_id if collector is not None else None
    spans = collector.spans if collector is not None else []

    try:
        db = get_observability_db()
        db.record_observation(
            request_id=request_id,
            trace_id=trace_id,
            endpoint=endpoint,
            method=method,
            status_code=status_code,
            total_latency_ms=total_latency_ms,
            spans=spans,
            token_record=obs_meta.get("token_record"),
            cost_record=obs_meta.get("cost_record"),
            model=obs_meta.get("model"),
            provider=obs_meta.get("provider"),
            question_length=obs_meta.get("question_length"),
            top_k=obs_meta.get("top_k"),
            source_count=obs_meta.get("source_count"),
            api_latency_ms=total_latency_ms,
            retrieval_latency_ms=obs_meta.get("retrieval_latency_ms"),
            reranking_latency_ms=obs_meta.get("reranking_latency_ms"),
            context_latency_ms=obs_meta.get("context_latency_ms"),
            llm_latency_ms=obs_meta.get("llm_latency_ms"),
            error_type=error_type,
            error_summary=redact_sensitive_text(error_summary),
        )
        if settings.prometheus_enabled:
            refresh_summary_gauges(db.get_summary_stats())
    except Exception as exc:
        logger.warning(
            "observability_persist_failed",
            extra={"fields": {"error_type": type(exc).__name__}},
        )


def _get_feedback_log_path() -> Path:
    configured = os.getenv("FEEDBACK_LOG_PATH", "").strip()
    if configured:
        return Path(configured)
    return PROJECT_ROOT / "reports" / "api_feedback.jsonl"


# --------------------------------------------------
# FASTAPI APP, INSTRUMENTATION & MIDDLEWARE
# --------------------------------------------------

_enable_docs = os.getenv("ENABLE_API_DOCS", "true").strip().lower() in ("1", "true", "yes", "on")

app = FastAPI(
    title="RAG Evaluation System API",
    description=(
        "Production-oriented Retrieval-Augmented Generation API powered by "
        "Hybrid Search (ChromaDB Dense + BM25 + RRF), Local Reranking, "
        "Google Gemini, and OpenTelemetry/Prometheus Observability."
    ),
    version=SERVICE_VERSION,
    docs_url="/docs" if _enable_docs else None,
    redoc_url="/redoc" if _enable_docs else None,
    openapi_url="/openapi.json" if _enable_docs else None,
)

# Allow React frontend origins (configurable via CORS_ALLOW_ORIGINS env var)
_cors_origins_raw = os.getenv(
    "CORS_ALLOW_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000",
)
_cors_origins = [o.strip() for o in _cors_origins_raw.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Request-ID"],
    expose_headers=["X-Request-ID", "X-Trace-ID", "Retry-After"],
)

instrument_fastapi_app(app)


@app.middleware("http")
async def request_context_and_logging_middleware(request: Request, call_next: Any) -> Response:
    """Attach correlation request IDs, OpenTelemetry trace collector, and JSON logs."""
    incoming_id = request.headers.get("X-Request-ID", "").strip()
    if incoming_id and _SAFE_REQUEST_ID_RE.match(incoming_id):
        request_id = incoming_id
    else:
        request_id = str(uuid.uuid4())

    set_request_id(request_id)
    collector = RequestTraceCollector(request_id=request_id)
    set_trace_collector(collector)

    request.state.request_id = request_id
    request.state.trace_id = collector.trace_id
    request.state.obs_meta = {}
    started_at = time.perf_counter()

    error_type: Optional[str] = None
    error_summary: Optional[str] = None
    status_code = 500

    try:
        with collector.span(
            "api_request",
            {"http.method": request.method, "http.route": request.url.path},
        ):
            response = await call_next(request)
            status_code = response.status_code
            if status_code >= 400:
                error_type = getattr(request.state, "error_type", f"http_{status_code}")
                error_summary = getattr(request.state, "error_summary", None)
    except Exception as exc:
        error_type = type(exc).__name__
        error_summary = str(exc)
        latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
        _persist_observation_safe(
            request=request,
            status_code=500,
            total_latency_ms=latency_ms,
            error_type=error_type,
            error_summary=error_summary,
        )
        log_event(
            logger,
            logging.ERROR,
            "http_request_failed",
            method=request.method,
            path=request.url.path,
            status_code=500,
            latency_ms=latency_ms,
            trace_id=collector.trace_id,
            error_type=error_type,
        )
        set_trace_collector(None)
        raise

    latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Trace-ID"] = collector.trace_id

    _persist_observation_safe(
        request=request,
        status_code=status_code,
        total_latency_ms=latency_ms,
        error_type=error_type,
        error_summary=error_summary,
    )

    log_event(
        logger,
        logging.INFO,
        "http_request",
        method=request.method,
        path=request.url.path,
        status_code=status_code,
        latency_ms=latency_ms,
        trace_id=collector.trace_id,
    )
    set_trace_collector(None)
    return response


# --------------------------------------------------
# EXCEPTION HANDLERS
# --------------------------------------------------

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None) or get_request_id()
    request.state.error_type = f"http_{exc.status_code}"
    request.state.error_summary = str(exc.detail)
    body = ErrorResponse(
        error="http_error",
        detail=str(exc.detail),
        request_id=req_id,
    )
    headers = dict(exc.headers or {})
    if req_id:
        headers["X-Request-ID"] = req_id
    return JSONResponse(
        status_code=exc.status_code,
        content=body.model_dump(),
        headers=headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None) or get_request_id()
    request.state.error_type = "validation_error"
    request.state.error_summary = "Request validation failed"
    sanitized_errors = [
        {
            "loc": ".".join(str(part) for part in err.get("loc", [])),
            "msg": err.get("msg", "Invalid value"),
        }
        for err in exc.errors()
    ]
    body = ErrorResponse(
        error="validation_error",
        detail=json.dumps(sanitized_errors),
        request_id=req_id,
    )
    headers = {"X-Request-ID": req_id} if req_id else {}
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=body.model_dump(),
        headers=headers,
    )


@app.exception_handler(CircuitBreakerOpenError)
async def circuit_breaker_exception_handler(
    request: Request,
    exc: CircuitBreakerOpenError,
) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None) or get_request_id()
    request.state.error_type = "circuit_breaker_open"
    request.state.error_summary = str(exc)
    log_event(
        logger,
        logging.WARNING,
        "gemini_circuit_open",
        path=request.url.path,
        retry_after_seconds=exc.retry_after_seconds,
    )
    body = ErrorResponse(
        error="service_unavailable",
        detail=str(exc),
        request_id=req_id,
    )
    headers = {"Retry-After": str(exc.retry_after_seconds)}
    if req_id:
        headers["X-Request-ID"] = req_id
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=body.model_dump(),
        headers=headers,
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None) or get_request_id()
    request.state.error_type = type(exc).__name__
    request.state.error_summary = redact_sensitive_text(str(exc))
    logger.exception(
        "unhandled_server_error",
        extra={
            "request_id": req_id,
            "fields": {
                "path": request.url.path,
                "method": request.method,
                "error_type": type(exc).__name__,
            },
        },
    )
    body = ErrorResponse(
        error="internal_server_error",
        detail="An internal error occurred while processing the request.",
        request_id=req_id,
    )
    headers = {"X-Request-ID": req_id} if req_id else {}
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=body.model_dump(),
        headers=headers,
    )


# --------------------------------------------------
# HEALTH, READINESS & METRICS ENDPOINTS (PUBLIC)
# --------------------------------------------------

@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["Observability"],
)
async def health_check() -> HealthResponse:
    """Liveness check confirming the FastAPI process is running."""
    return HealthResponse(
        status="ok",
        service=SERVICE_NAME,
        version=SERVICE_VERSION,
        timestamp_utc=datetime.now(timezone.utc).isoformat(),
    )


@app.get(
    "/ready",
    response_model=ReadinessResponse,
    tags=["Observability"],
    responses={503: {"model": ReadinessResponse}},
)
async def readiness_check(response: Response) -> ReadinessResponse:
    """Readiness check verifying env configuration and ChromaDB availability."""
    google_configured = bool(os.getenv("GOOGLE_API_KEY", "").strip())
    auth_configured = is_auth_configured()

    total_chunks: Optional[int] = None
    unique_chunks: Optional[int] = None
    duplicate_chunks: Optional[int] = None
    details: Optional[str] = None
    store_ok = False

    if not Path(CHROMA_PATH).exists():
        details = f"ChromaDB directory not found: {CHROMA_PATH}"
    else:
        try:
            stats = get_collection_stats(
                collection_name=COLLECTION_NAME,
                persist_directory=CHROMA_PATH,
            )
            total_chunks = int(stats["total_chunks"])
            unique_chunks = int(stats["unique_chunks"])
            duplicate_chunks = int(stats["duplicate_chunks"])
            store_ok = total_chunks > 0
            if not store_ok:
                details = f"Collection '{COLLECTION_NAME}' is empty."
        except Exception as error:
            details = f"Vector store check failed: {type(error).__name__}: {error}"

    ready = google_configured and auth_configured and store_ok
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        if details is None:
            missing = []
            if not google_configured:
                missing.append("GOOGLE_API_KEY")
            if not auth_configured:
                missing.append("RAG_API_KEY")
            details = f"Missing configuration: {', '.join(missing)}"

    return ReadinessResponse(
        status="ready" if ready else "not_ready",
        collection_name=COLLECTION_NAME,
        chroma_path=CHROMA_PATH,
        total_chunks=total_chunks,
        unique_chunks=unique_chunks,
        duplicate_chunks=duplicate_chunks,
        google_api_key_configured=google_configured,
        rag_api_auth_configured=auth_configured,
        details=details,
    )


@app.get(
    "/metrics",
    tags=["Observability"],
    include_in_schema=True,
)
async def prometheus_metrics() -> Response:
    """Expose Prometheus-compatible metrics (no PII, secrets, or prompts in labels)."""
    settings = get_observability_settings()
    if not settings.prometheus_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prometheus metrics endpoint is disabled.",
        )

    if settings.observability_enabled:
        try:
            refresh_summary_gauges(get_observability_db().get_summary_stats())
        except Exception:
            pass

    payload, content_type = render_prometheus_metrics()
    return Response(content=payload, media_type=content_type)


# --------------------------------------------------
# RAG ENDPOINTS (PROTECTED + RATE LIMITED + TRACED)
# --------------------------------------------------

@app.post(
    "/api/v1/query",
    response_model=RAGResponse,
    tags=["RAG"],
    responses={
        401: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def query_rag(
    payload: QueryRequest,
    request: Request,
    client_identity: str = Depends(enforce_rate_limit),
) -> RAGResponse:
    """Single-turn RAG query using Hybrid Search (Dense + BM25 + RRF) + Reranking."""
    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
    collector = get_trace_collector()
    model_name = _active_model_name()
    total_start = time.perf_counter()

    # Query processing span
    if collector is not None:
        with collector.span("query_processing", {"rag.top_k": payload.top_k}):
            clean_question = payload.question.strip()
    else:
        clean_question = payload.question.strip()

    # Hybrid retrieval & reranking spans
    documents, retrieval_latency_ms, reranking_latency_ms = _run_traced_retrieval(
        query=clean_question,
        top_k=payload.top_k,
        use_hybrid=payload.use_hybrid,
        use_reranker=payload.use_reranker,
        collector=collector,
    )

    token_rec: Optional[TokenUsageRecord] = None
    cost_rec: Optional[CostRecord] = None
    context_latency_ms = 0.0
    generation_latency_ms = 0.0

    if not documents:
        answer = "I don't have enough information in the provided documents."
        source_items: List[SourceItem] = []
        source_citations: List[str] = []
    else:
        # Context construction span (wraps retrieved docs as untrusted data)
        ctx_start = time.perf_counter()
        if collector is not None:
            with collector.span("context_construction", {"rag.chunk_count": len(documents)}):
                context, injection_signals = build_untrusted_context(documents)
                formatted_prompt = rag_pipeline.prompt.invoke(
                    {"context": context, "question": clean_question}
                )
        else:
            context, injection_signals = build_untrusted_context(documents)
            formatted_prompt = rag_pipeline.prompt.invoke(
                {"context": context, "question": clean_question}
            )
        context_latency_ms = round((time.perf_counter() - ctx_start) * 1000.0, 2)

        if injection_signals:
            log_event(
                logger,
                logging.WARNING,
                "prompt_injection_signal_detected",
                signal_count=len(injection_signals),
                signals=injection_signals,
            )

        # LLM generation span (guarded by timeout, retry backoff, and circuit breaker)
        gen_start = time.perf_counter()
        if collector is not None:
            with collector.span("llm_generation", {"llm.model": model_name}):
                llm_response = invoke_llm_with_resilience(
                    lambda: rag_pipeline.llm.invoke(formatted_prompt),
                    operation="api_query_generation",
                )
        else:
            llm_response = invoke_llm_with_resilience(
                lambda: rag_pipeline.llm.invoke(formatted_prompt),
                operation="api_query_generation",
            )
        generation_latency_ms = round((time.perf_counter() - gen_start) * 1000.0, 2)

        # Response formatting span
        if collector is not None:
            with collector.span("response_formatting"):
                answer = rag_pipeline.extract_text(llm_response)
                source_items = _documents_to_source_items(documents)
                source_citations = rag_pipeline.format_sources(documents, include_section=True)
        else:
            answer = rag_pipeline.extract_text(llm_response)
            source_items = _documents_to_source_items(documents)
            source_citations = rag_pipeline.format_sources(documents, include_section=True)

        token_rec = record_token_usage(
            response=llm_response,
            input_text=f"{context}\n{clean_question}",
            output_text=answer,
            model=model_name,
            provider="google",
        )
        cost_rec = calculate_cost(token_rec)

    total_latency_ms = round((time.perf_counter() - total_start) * 1000.0, 2)

    request.state.obs_meta = {
        "model": model_name,
        "provider": "google",
        "question_length": len(clean_question),
        "top_k": payload.top_k,
        "source_count": len(source_items),
        "retrieval_latency_ms": retrieval_latency_ms,
        "reranking_latency_ms": reranking_latency_ms,
        "context_latency_ms": context_latency_ms,
        "llm_latency_ms": generation_latency_ms,
        "token_record": token_rec,
        "cost_record": cost_rec,
    }

    api_token_usage = _to_api_token_usage(token_rec)
    log_event(
        logger,
        logging.INFO,
        "rag_query_completed",
        client_id=client_identity,
        trace_id=collector.trace_id if collector else None,
        model=model_name,
        question_length=len(clean_question),
        top_k=payload.top_k,
        use_hybrid=payload.use_hybrid,
        use_reranker=payload.use_reranker,
        source_count=len(source_items),
        retrieval_latency_ms=retrieval_latency_ms,
        reranking_latency_ms=reranking_latency_ms,
        context_latency_ms=context_latency_ms,
        generation_latency_ms=generation_latency_ms,
        total_latency_ms=total_latency_ms,
        token_usage=api_token_usage.model_dump() if api_token_usage else None,
        token_source=token_rec.token_source if token_rec else None,
    )

    return RAGResponse(
        request_id=request_id,
        answer=answer,
        sources=source_items,
        source_citations=source_citations,
        retrieval_latency_ms=retrieval_latency_ms,
        generation_latency_ms=generation_latency_ms,
        total_latency_ms=total_latency_ms,
        token_usage=api_token_usage,
    )


@app.post(
    "/api/v1/chat",
    response_model=RAGResponse,
    tags=["RAG"],
    responses={
        401: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def chat_rag(
    payload: ChatRequest,
    request: Request,
    client_identity: str = Depends(enforce_rate_limit),
) -> RAGResponse:
    """Multi-turn conversational RAG with query contextualization and full tracing."""
    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
    collector = get_trace_collector()
    model_name = _active_model_name()
    total_start = time.perf_counter()

    # Query processing + contextualization
    if collector is not None:
        with collector.span("query_processing", {"rag.history_turns": len(payload.history)}):
            chat_history = _format_chat_history(payload.history)
            standalone_question, ctx_token_rec, ctx_latency_ms = _contextualize_query(
                payload.question, chat_history, model_name
            )
    else:
        chat_history = _format_chat_history(payload.history)
        standalone_question, ctx_token_rec, ctx_latency_ms = _contextualize_query(
            payload.question, chat_history, model_name
        )

    # Hybrid retrieval & reranking
    documents, retrieval_latency_ms, reranking_latency_ms = _run_traced_retrieval(
        query=standalone_question,
        top_k=payload.top_k,
        use_hybrid=payload.use_hybrid,
        use_reranker=payload.use_reranker,
        collector=collector,
    )

    answer_token_rec: Optional[TokenUsageRecord] = None
    context_latency_ms = 0.0
    ans_latency_ms = 0.0

    if not documents:
        answer = "I don't have enough information in the provided documents."
        source_items: List[SourceItem] = []
        source_citations: List[str] = []
    else:
        chat_prompt = ChatPromptTemplate.from_template(
            "You are an enterprise AI assistant.\n\n"
            + DEFENSIVE_SYSTEM_RULES
            + "\n- Use conversation history only to resolve references.\n\n"
            "Conversation History:\n{chat_history}\n\n"
            "Retrieved Context:\n{context}\n\n"
            "Latest User Question:\n{question}\n\n"
            "Standalone Question Used for Retrieval:\n{standalone_question}\n\n"
            "Answer:"
        )

        ctx_start = time.perf_counter()
        if collector is not None:
            with collector.span("context_construction", {"rag.chunk_count": len(documents)}):
                context, injection_signals = build_untrusted_context(documents)
                formatted_prompt = chat_prompt.invoke(
                    {
                        "chat_history": chat_history,
                        "context": context,
                        "question": payload.question,
                        "standalone_question": standalone_question,
                    }
                )
        else:
            context, injection_signals = build_untrusted_context(documents)
            formatted_prompt = chat_prompt.invoke(
                {
                    "chat_history": chat_history,
                    "context": context,
                    "question": payload.question,
                    "standalone_question": standalone_question,
                }
            )
        context_latency_ms = round((time.perf_counter() - ctx_start) * 1000.0, 2)

        if injection_signals:
            log_event(
                logger,
                logging.WARNING,
                "prompt_injection_signal_detected",
                signal_count=len(injection_signals),
                signals=injection_signals,
            )

        ans_start = time.perf_counter()
        if collector is not None:
            with collector.span("llm_generation", {"llm.model": model_name}):
                llm_response = invoke_llm_with_resilience(
                    lambda: rag_pipeline.llm.invoke(formatted_prompt),
                    operation="api_chat_generation",
                )
        else:
            llm_response = invoke_llm_with_resilience(
                lambda: rag_pipeline.llm.invoke(formatted_prompt),
                operation="api_chat_generation",
            )
        ans_latency_ms = (time.perf_counter() - ans_start) * 1000.0

        if collector is not None:
            with collector.span("response_formatting"):
                answer = rag_pipeline.extract_text(llm_response)
                source_items = _documents_to_source_items(documents)
                source_citations = rag_pipeline.format_sources(documents, include_section=True)
        else:
            answer = rag_pipeline.extract_text(llm_response)
            source_items = _documents_to_source_items(documents)
            source_citations = rag_pipeline.format_sources(documents, include_section=True)

        answer_token_rec = record_token_usage(
            response=llm_response,
            input_text=f"{chat_history}\n{context}\n{payload.question}",
            output_text=answer,
            model=model_name,
            provider="google",
        )

    generation_latency_ms = round(ctx_latency_ms + ans_latency_ms, 2)
    merged_tokens = merge_token_records(ctx_token_rec, answer_token_rec)
    cost_rec = calculate_cost(merged_tokens) if merged_tokens is not None else None
    total_latency_ms = round((time.perf_counter() - total_start) * 1000.0, 2)

    request.state.obs_meta = {
        "model": model_name,
        "provider": "google",
        "question_length": len(payload.question),
        "top_k": payload.top_k,
        "source_count": len(source_items),
        "retrieval_latency_ms": retrieval_latency_ms,
        "reranking_latency_ms": reranking_latency_ms,
        "context_latency_ms": context_latency_ms,
        "llm_latency_ms": generation_latency_ms,
        "token_record": merged_tokens,
        "cost_record": cost_rec,
    }

    api_token_usage = _to_api_token_usage(merged_tokens)
    log_event(
        logger,
        logging.INFO,
        "rag_chat_completed",
        client_id=client_identity,
        trace_id=collector.trace_id if collector else None,
        session_id=payload.session_id,
        history_turns=len(payload.history),
        model=model_name,
        question_length=len(payload.question),
        top_k=payload.top_k,
        source_count=len(source_items),
        retrieval_latency_ms=retrieval_latency_ms,
        reranking_latency_ms=reranking_latency_ms,
        context_latency_ms=context_latency_ms,
        generation_latency_ms=generation_latency_ms,
        total_latency_ms=total_latency_ms,
        token_usage=api_token_usage.model_dump() if api_token_usage else None,
        token_source=merged_tokens.token_source if merged_tokens else None,
    )

    return RAGResponse(
        request_id=request_id,
        answer=answer,
        sources=source_items,
        source_citations=source_citations,
        standalone_question=standalone_question,
        session_id=payload.session_id,
        retrieval_latency_ms=retrieval_latency_ms,
        generation_latency_ms=generation_latency_ms,
        total_latency_ms=total_latency_ms,
        token_usage=api_token_usage,
    )


@app.post(
    "/api/v1/feedback",
    response_model=FeedbackResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Feedback"],
    responses={
        401: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
async def submit_feedback(
    payload: FeedbackRequest,
    request: Request,
    client_identity: str = Depends(enforce_rate_limit),
) -> FeedbackResponse:
    """Record user feedback for a previous RAG API response."""
    collector = get_trace_collector()
    feedback_id = str(uuid.uuid4())
    timestamp_utc = datetime.now(timezone.utc).isoformat()

    record = {
        "feedback_id": feedback_id,
        "request_id": payload.request_id,
        "rating": payload.rating,
        "helpful": payload.helpful,
        "comment": payload.comment,
        "timestamp_utc": timestamp_utc,
        "client_id": client_identity,
    }

    if collector is not None:
        with collector.span("response_formatting"):
            feedback_path = _get_feedback_log_path()
            feedback_path.parent.mkdir(parents=True, exist_ok=True)
            with feedback_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    else:
        feedback_path = _get_feedback_log_path()
        feedback_path.parent.mkdir(parents=True, exist_ok=True)
        with feedback_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    request.state.obs_meta = {"source_count": 0}

    log_event(
        logger,
        logging.INFO,
        "feedback_recorded",
        feedback_id=feedback_id,
        trace_id=collector.trace_id if collector else None,
        target_request_id=payload.request_id,
        rating=payload.rating,
        helpful=payload.helpful,
        has_comment=bool(payload.comment),
    )

    return FeedbackResponse(
        status="recorded",
        feedback_id=feedback_id,
        request_id=payload.request_id,
        timestamp_utc=timestamp_utc,
    )


@app.get(
    "/api/v1/evaluation/latest",
    response_model=EvaluationSummaryResponse,
    tags=["Evaluation"],
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
async def get_latest_evaluation_summary(
    client_identity: str = Depends(enforce_rate_limit),
) -> EvaluationSummaryResponse:
    """Return the latest saved RAGAS evaluation metadata and summary (protected)."""
    report_path = PROJECT_ROOT / "reports" / "optimized_ragas_evaluation_report.json"
    if not report_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No saved evaluation report found.",
        )

    try:
        raw = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to load saved evaluation report.",
        ) from error

    log_event(
        logger,
        logging.INFO,
        "evaluation_summary_accessed",
        client_id=client_identity,
    )
    return EvaluationSummaryResponse(
        metadata=raw.get("metadata", {}) if isinstance(raw.get("metadata"), dict) else {},
        summary=raw.get("summary", {}) if isinstance(raw.get("summary"), dict) else {},
    )


# Module 50: Mount backward-compatible Enterprise Platform API routes (`/api/v2/*`)
from src.enterprise_api import router as enterprise_v2_router

app.include_router(enterprise_v2_router)
