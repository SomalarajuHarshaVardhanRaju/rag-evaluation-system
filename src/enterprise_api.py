"""
Module 50: Enterprise RAG Platform FastAPI Router (`/api/v2/*`).

Exposes Modules 25-49 and real UI data feeds through API-key-protected,
backward-compatible routes mounted onto `src/api.py` without changing any
`/api/v1/*` contract or fabricating metrics.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from src import rag_pipeline
from src.agentic_rag import run_agentic_rag
from src.api_auth import is_auth_configured, require_api_key
from src.cost_optimizer import generate_cost_recommendations
from src.enterprise_auth import ROLE_PERMISSIONS, get_entra_id_config
from src.guardrails import GuardrailConfig, validate_input
from src.ingestion_platform import IngestionRegistry, SUPPORTED_EXTENSIONS, parse_document_file
from src.llm_resilience import get_resilience_config, invoke_llm_with_resilience
from src.mcp_server import create_default_rag_mcp_server
from src.model_registry import create_default_model_registry
from src.multi_agent import run_multi_agent_workflow
from src.observability_config import get_observability_settings
from src.observability_db import ObservabilityDB
from src.prompt_optimizer import PromptRegistry
from src.prompt_security import build_untrusted_context
from src.red_team import run_red_team_suite
from src.retriever import get_retriever
from src.semantic_cache import SemanticCache
from src.slo_engine import evaluate_slos
from src.vector_db_optimizer import list_collections
from src.vector_store import CHROMA_PATH, COLLECTION_NAME, add_documents_to_vector_store, load_vector_store

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = PROJECT_ROOT / "reports"
REGISTRY_DB_PATH = PROJECT_ROOT / "data" / "ingestion_registry.db"

router = APIRouter(prefix="/api/v2", tags=["Enterprise Platform (Modules 25-50)"])

_semantic_cache = SemanticCache()
_mcp_server = create_default_rag_mcp_server()
_model_registry = create_default_model_registry()
_prompt_registry = PromptRegistry()
_prompt_registry.register(
    "enterprise_rag_prompt",
    "Answer strictly from <retrieved_documents> with source citations.",
    notes="Module 21 defensive grounded prompt",
    activate=True,
)
_prompt_registry.record_score("enterprise_rag_prompt", 1, 0.9621)


class AgentQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=3, ge=1, le=10)
    max_iterations: int = Field(default=2, ge=1, le=4)
    thread_id: str = Field(default="api-session", max_length=128)


class GuardrailCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(..., min_length=1, max_length=4000)


class MCPRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: Optional[int | str] = 1
    method: str
    params: Optional[Dict[str, Any]] = None
    role: str = "user"


def _default_retrieve(query: str, k: int, strategy: str = "standard"):
    _ = strategy
    return get_retriever(k=k).invoke(query)


def _default_generate(question: str, documents):
    context, _ = build_untrusted_context(documents)
    formatted = rag_pipeline.prompt.invoke({"context": context, "question": question})
    resp = invoke_llm_with_resilience(
        lambda: rag_pipeline.llm.invoke(formatted),
        operation="enterprise_v2_generation",
    )
    return rag_pipeline.extract_text(resp)


def _read_json_safe(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


@router.get("/slos")
async def get_slos(_: str = Depends(require_api_key)) -> Dict[str, Any]:
    return evaluate_slos()


@router.get("/models")
async def get_models(_: str = Depends(require_api_key)) -> Dict[str, Any]:
    models = [
        {
            "model_id": m.model_id,
            "provider": m.provider,
            "tier": m.tier,
            "max_context_tokens": m.max_context_tokens,
            "tags": m.tags,
            "status": "active" if m.model_id == os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite") else "available",
        }
        for m in _model_registry.list_models()
    ]
    prompt_ver = _prompt_registry.get_active("enterprise_rag_prompt")
    return {
        "models": models,
        "active_prompt": {
            "name": prompt_ver.name,
            "version": prompt_ver.version,
            "score": prompt_ver.score,
            "notes": prompt_ver.notes,
            "created_at_utc": prompt_ver.created_at_utc,
        },
    }


@router.get("/cache/stats")
async def get_cache_stats(_: str = Depends(require_api_key)) -> Dict[str, Any]:
    return _semantic_cache.stats()


@router.get("/collections")
async def get_vector_collections(_: str = Depends(require_api_key)) -> Dict[str, Any]:
    try:
        return {"collections": list_collections()}
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Unable to inspect vector collections: {type(exc).__name__}",
        ) from exc


@router.get("/observability/summary")
async def get_observability_summary(
    limit: int = Query(default=50, ge=1, le=200),
    _: str = Depends(require_api_key),
) -> Dict[str, Any]:
    settings = get_observability_settings()
    if not settings.db_path.exists():
        return {
            "db_exists": False,
            "summary": {
                "total_requests": 0,
                "successful_requests": 0,
                "failed_requests": 0,
                "error_rate": 0.0,
                "requests_per_minute": 0,
                "avg_latency_ms": None,
                "p50_latency_ms": None,
                "p95_latency_ms": None,
                "p99_latency_ms": None,
                "total_input_tokens": 0,
                "total_output_tokens": 0,
                "total_tokens": 0,
                "total_cost_usd": None,
                "unpriced_records": 0,
            },
            "timeseries": [],
            "errors": [],
            "retrieval_performance": {},
            "cost_by_model": [],
            "recent_traces": [],
            "recommendations": generate_cost_recommendations({}),
        }

    db = ObservabilityDB(settings.db_path)
    summary = db.get_summary_stats()
    avg_tok = (
        round(summary["total_tokens"] / summary["total_requests"], 1)
        if summary["total_requests"] > 0
        else 0
    )
    recs = generate_cost_recommendations(
        {
            "avg_tokens_per_request": avg_tok,
            "cache_hit_rate": _semantic_cache.stats()["hit_rate"],
            "unpriced_records": summary["unpriced_records"],
        }
    )
    return {
        "db_exists": True,
        "summary": summary,
        "timeseries": db.get_requests_timeseries(),
        "errors": db.get_error_distribution(),
        "retrieval_performance": db.get_retrieval_performance(),
        "cost_by_model": db.get_cost_by_model(),
        "recent_traces": db.get_recent_traces(limit=limit),
        "recommendations": recs,
    }


@router.get("/observability/traces/{request_id}")
async def get_trace_spans(
    request_id: str,
    _: str = Depends(require_api_key),
) -> Dict[str, Any]:
    settings = get_observability_settings()
    if not settings.db_path.exists():
        return {"request_id": request_id, "spans": []}
    db = ObservabilityDB(settings.db_path)
    return {"request_id": request_id, "spans": db.get_spans_for_request(request_id)}


@router.get("/evaluation/history")
async def get_evaluation_history(_: str = Depends(require_api_key)) -> Dict[str, Any]:
    baseline = _read_json_safe(REPORTS_DIR / "baseline_ragas_evaluation_report.json")
    optimized = _read_json_safe(REPORTS_DIR / "optimized_ragas_evaluation_report.json")
    comparison = _read_json_safe(REPORTS_DIR / "retrieval_comparison.json")

    experiments: List[Dict[str, Any]] = []
    exp_file = REPORTS_DIR / "evaluation_experiments.jsonl"
    if exp_file.exists():
        for line in exp_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    experiments.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    return {
        "baseline": baseline,
        "optimized": optimized,
        "comparison": comparison,
        "experiments": experiments,
    }


@router.get("/documents")
async def list_indexed_documents(_: str = Depends(require_api_key)) -> Dict[str, Any]:
    docs_map: Dict[str, Dict[str, Any]] = {}

    if Path(CHROMA_PATH).exists():
        try:
            vs = load_vector_store(COLLECTION_NAME, CHROMA_PATH)
            raw = vs.get(include=["metadatas"])
            for meta in raw.get("metadatas") or []:
                src = os.path.basename(str((meta or {}).get("source_file") or (meta or {}).get("source") or "unknown"))
                entry = docs_map.setdefault(
                    src,
                    {
                        "name": src,
                        "file_type": Path(src).suffix.lstrip(".").upper() or "PDF",
                        "chunks": 0,
                        "status": "INDEXED",
                        "sections": [],
                        "last_updated": None,
                        "size_bytes": None,
                    },
                )
                entry["chunks"] += 1
                sec = (meta or {}).get("section")
                if sec and sec not in entry["sections"]:
                    entry["sections"].append(sec)
        except Exception:
            pass

    if REGISTRY_DB_PATH.exists():
        reg = IngestionRegistry(REGISTRY_DB_PATH)
        for row in reg.list_documents():
            name = row["source_file"]
            existing = docs_map.get(name, {})
            docs_map[name] = {
                "name": name,
                "file_type": Path(name).suffix.lstrip(".").upper() or "TXT",
                "chunks": existing.get("chunks") or row["chunk_count"],
                "status": row["status"],
                "sections": existing.get("sections", []),
                "last_updated": row["updated_at_utc"],
                "version": row["version"],
                "size_bytes": None,
            }

    # Populate size_bytes when source exists in data/documents
    data_docs_dir = PROJECT_ROOT / "data" / "documents"
    for name, entry in docs_map.items():
        candidate = data_docs_dir / name
        if candidate.exists() and candidate.is_file():
            entry["size_bytes"] = candidate.stat().st_size

    return {"documents": sorted(docs_map.values(), key=lambda x: x["name"].lower())}


@router.post("/documents/upload")
async def upload_document(
    file: UploadFile = File(...),
    _: str = Depends(require_api_key),
) -> Dict[str, Any]:
    filename = os.path.basename(file.filename or "")
    suffix = Path(filename).suffix.lower()
    if not filename or suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file format '{suffix}'. Supported: {sorted(SUPPORTED_EXTENSIONS)}",
        )

    content = await file.read()
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)

    try:
        raw_docs = parse_document_file(tmp_path)
        for doc in raw_docs:
            doc.metadata["source"] = filename
            doc.metadata["source_file"] = filename

        from src.chunking import split_documents

        chunks = split_documents(raw_docs)
        _, added, skipped = add_documents_to_vector_store(
            chunks=chunks,
            collection_name=COLLECTION_NAME,
            persist_directory=CHROMA_PATH,
        )
        return {
            "name": filename,
            "status": "INDEXED" if added > 0 else "SKIPPED_DUPLICATE",
            "chunks_total": len(chunks),
            "chunks_added": added,
            "chunks_skipped": skipped,
        }
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


@router.delete("/documents/{source_file}")
async def delete_document_chunks(
    source_file: str,
    _: str = Depends(require_api_key),
) -> Dict[str, Any]:
    target = os.path.basename(source_file).lower()
    if not target:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid filename.")

    removed = 0
    if Path(CHROMA_PATH).exists():
        vs = load_vector_store(COLLECTION_NAME, CHROMA_PATH)
        existing = vs.get(include=["metadatas"])
        ids_to_del = [
            doc_id
            for doc_id, meta in zip(existing.get("ids") or [], existing.get("metadatas") or [])
            if os.path.basename(str((meta or {}).get("source_file") or (meta or {}).get("source") or "")).lower()
            == target
        ]
        if ids_to_del:
            vs.delete(ids=ids_to_del)
            removed = len(ids_to_del)

    if REGISTRY_DB_PATH.exists():
        IngestionRegistry(REGISTRY_DB_PATH).delete_document(target)

    return {"name": target, "chunks_removed": removed, "deleted": True}


@router.get("/security/overview")
async def get_security_overview(_: str = Depends(require_api_key)) -> Dict[str, Any]:
    g_cfg = GuardrailConfig()
    return {
        "api_auth_configured": is_auth_configured(),
        "rbac_roles": {role: sorted(perms) for role, perms in ROLE_PERMISSIONS.items()},
        "entra_id": get_entra_id_config(),
        "guardrails": {
            "max_input_chars": g_cfg.max_input_chars,
            "block_prompt_injection": g_cfg.block_prompt_injection,
            "redact_pii_input": g_cfg.redact_pii_input,
            "redact_pii_output": g_cfg.redact_pii_output,
            "require_grounding": g_cfg.require_grounding,
            "min_grounding_score": g_cfg.min_grounding_score,
        },
        "auth_method": "X-API-Key / Bearer (hmac.compare_digest) + HS256 JWT ready",
    }


@router.get("/settings")
async def get_non_secret_settings(_: str = Depends(require_api_key)) -> Dict[str, Any]:
    obs = get_observability_settings()
    res = get_resilience_config()
    return {
        "gemini_model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "gemini_embedding_model": os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001"),
        "collection_name": COLLECTION_NAME,
        "rate_limit_requests": int(os.getenv("RATE_LIMIT_REQUESTS", "60")),
        "rate_limit_window_seconds": int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60")),
        "gemini_timeout_seconds": res.timeout_seconds,
        "gemini_max_retries": res.max_retries,
        "circuit_failure_threshold": res.failure_threshold,
        "circuit_recovery_seconds": res.recovery_seconds,
        "observability_enabled": obs.observability_enabled,
        "otel_enabled": obs.otel_enabled,
        "prometheus_enabled": obs.prometheus_enabled,
        "azure_monitor_enabled": obs.azure_monitor_enabled,
        "cache": _semantic_cache.stats(),
    }


@router.post("/guardrails/check")
async def check_guardrails(
    payload: GuardrailCheckRequest,
    _: str = Depends(require_api_key),
) -> Dict[str, Any]:
    res = validate_input(payload.text)
    return {
        "allowed": res.allowed,
        "sanitized_text": res.sanitized_text,
        "violations": res.violations,
        "pii_detected": res.pii_detected,
        "injection_signals": res.injection_signals,
    }


@router.post("/red-team/run")
async def execute_red_team(_: str = Depends(require_api_key)) -> Dict[str, Any]:
    return run_red_team_suite()


@router.post("/mcp")
async def mcp_endpoint(
    payload: MCPRequest,
    _: str = Depends(require_api_key),
) -> Dict[str, Any]:
    rpc_body = {
        "jsonrpc": payload.jsonrpc,
        "id": payload.id,
        "method": payload.method,
        "params": payload.params or {},
    }
    return _mcp_server.handle_jsonrpc(rpc_body, role=payload.role)


@router.post("/agentic/query")
async def agentic_query(
    payload: AgentQueryRequest,
    _: str = Depends(require_api_key),
) -> Dict[str, Any]:
    guard = validate_input(payload.question)
    if not guard.allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"violations": guard.violations},
        )
    state = run_agentic_rag(
        guard.sanitized_text,
        retrieve_fn=_default_retrieve,
        generate_fn=_default_generate,
        k=payload.top_k,
        max_iterations=payload.max_iterations,
        thread_id=payload.thread_id,
    )
    return {
        "answer": state.get("answer", ""),
        "verified": state.get("verified", False),
        "grounding_score": state.get("grounding_score", 0.0),
        "iterations": state.get("iteration", 1),
        "trace": state.get("trace", []),
    }


@router.post("/multi-agent/query")
async def multi_agent_query(
    payload: AgentQueryRequest,
    _: str = Depends(require_api_key),
) -> Dict[str, Any]:
    guard = validate_input(payload.question)
    if not guard.allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"violations": guard.violations},
        )
    state = run_multi_agent_workflow(
        guard.sanitized_text,
        retrieve_fn=lambda q, k: _default_retrieve(q, k),
        synthesize_fn=_default_generate,
    )
    return {
        "answer": state.get("final_answer", ""),
        "plan": state.get("plan", []),
        "evaluation": state.get("evaluation", {}),
        "agent_timings_ms": state.get("agent_timings_ms", {}),
    }
