"""
Module 19: OpenTelemetry End-to-End Request Tracing & Span Collection.

Captures structured spans across the RAG lifecycle:
  api_request -> authentication -> query_processing -> hybrid_retrieval ->
  reranking -> context_construction -> llm_generation -> response_formatting

Redacts secrets/API keys/bearer tokens from any recorded error details.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased
from opentelemetry.trace import Status, StatusCode

from src.observability_config import get_observability_settings

logger = logging.getLogger(__name__)

# Attribute names that must NEVER be exported to Application Insights
_FORBIDDEN_SPAN_ATTR_MARKERS = (
    "prompt",
    "question",
    "answer",
    "api_key",
    "apikey",
    "authorization",
    "secret",
    "password",
    "cookie",
    "document_content",
    "retrieved_document",
    "connection_string",
)

# Regexes to redact accidental secrets in error strings
_REDACTION_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE),
    re.compile(r"(AIza[0-9A-Za-z\-_]{12,})"),
    re.compile(r"((?:api[_-]?key|secret|password|token)\s*[=:]\s*['\"]?)([^'\"\s,;]+)", re.IGNORECASE),
)

_provider_initialized = False
_azure_exporter_initialized = False
_instrumented_apps: set[int] = set()

_trace_collector_var: ContextVar[Optional["RequestTraceCollector"]] = ContextVar(
    "rag_trace_collector", default=None
)


class PrivacyRedactingSpanProcessor(SpanProcessor):
    """
    Sanitizes span attributes before export so raw prompts, API keys, and
    confidential retrieved documents never reach Application Insights.
    """

    def on_start(self, span: Any, parent_context: Any = None) -> None:
        return None

    def on_end(self, span: Any) -> None:
        attrs = getattr(span, "_attributes", None)
        if not attrs or not isinstance(attrs, dict):
            return
        for key in list(attrs.keys()):
            lowered = str(key).lower()
            if any(marker in lowered for marker in _FORBIDDEN_SPAN_ATTR_MARKERS):
                attrs[key] = "[REDACTED]"
            elif isinstance(attrs[key], str):
                attrs[key] = redact_sensitive_text(attrs[key]) or ""

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


def configure_azure_monitor_exporter(provider: TracerProvider) -> bool:
    """
    Attach Azure Monitor Application Insights OTel exporter when configured.

    Keeps local observability fully intact when APPLICATIONINSIGHTS_CONNECTION_STRING
    is unset or AZURE_MONITOR_ENABLED is false.
    """
    global _azure_exporter_initialized
    if _azure_exporter_initialized:
        return True

    settings = get_observability_settings()
    if not settings.azure_monitor_enabled or not settings.applicationinsights_connection_string:
        return False

    try:
        from azure.monitor.opentelemetry.exporter import AzureMonitorTraceExporter
    except ImportError:
        logger.warning(
            "azure-monitor-opentelemetry-exporter is not installed; "
            "continuing with local observability only."
        )
        return False

    try:
        exporter = AzureMonitorTraceExporter.from_connection_string(
            settings.applicationinsights_connection_string
        )
        provider.add_span_processor(PrivacyRedactingSpanProcessor())
        provider.add_span_processor(BatchSpanProcessor(exporter))
        _azure_exporter_initialized = True
        logger.info("Azure Application Insights OpenTelemetry exporter enabled.")
        return True
    except Exception as exc:
        logger.warning(
            "Failed to initialize Azure Application Insights exporter (%s); "
            "continuing with local observability only.",
            type(exc).__name__,
        )
        return False


def redact_sensitive_text(text: Optional[str]) -> Optional[str]:
    """Mask potential API keys, tokens, or secrets inside error descriptions."""
    if not text:
        return None
    sanitized = str(text)
    sanitized = _REDACTION_PATTERNS[0].sub(r"\1[REDACTED]", sanitized)
    sanitized = _REDACTION_PATTERNS[1].sub("[REDACTED_KEY]", sanitized)
    sanitized = _REDACTION_PATTERNS[2].sub(r"\1[REDACTED]", sanitized)
    return sanitized[:500]


def configure_opentelemetry() -> trace.Tracer:
    """Initialize the OpenTelemetry TracerProvider once and return the service tracer."""
    global _provider_initialized
    settings = get_observability_settings()

    if settings.otel_enabled and not _provider_initialized:
        resource = Resource(attributes={"service.name": settings.otel_service_name})
        current = trace.get_tracer_provider()
        if not isinstance(current, TracerProvider):
            provider = TracerProvider(
                resource=resource,
                sampler=TraceIdRatioBased(settings.otel_sampling_ratio),
            )
            trace.set_tracer_provider(provider)
            configure_azure_monitor_exporter(provider)
        else:
            configure_azure_monitor_exporter(current)
        _provider_initialized = True

    return trace.get_tracer(settings.otel_service_name)


def instrument_fastapi_app(app: Any) -> bool:
    """Attach OpenTelemetry FastAPI instrumentation safely and idempotently."""
    settings = get_observability_settings()
    if not settings.otel_enabled:
        return False

    app_id = id(app)
    if app_id in _instrumented_apps:
        return True

    configure_opentelemetry()
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app)
        _instrumented_apps.add(app_id)
        return True
    except Exception:
        return False


class RequestTraceCollector:
    """
    Collects structured trace spans for a single HTTP request, correlated by
    both `request_id` and OpenTelemetry `trace_id`.
    """

    def __init__(self, request_id: str, trace_id: Optional[str] = None) -> None:
        self.request_id = request_id
        self.trace_id = trace_id or uuid.uuid4().hex
        self.spans: List[Dict[str, Any]] = []
        self._span_stack: List[str] = []
        self._tracer = configure_opentelemetry()

    @property
    def current_parent_span_id(self) -> Optional[str]:
        return self._span_stack[-1] if self._span_stack else None

    @contextmanager
    def span(
        self,
        operation_name: str,
        attributes: Optional[Dict[str, Any]] = None,
    ) -> Iterator[Dict[str, Any]]:
        """Record a timed child span in both OpenTelemetry and the local collector."""
        parent_span_id = self.current_parent_span_id
        span_id = uuid.uuid4().hex[:16]
        start_dt = datetime.now(timezone.utc)
        start_perf = time.perf_counter()

        span_record: Dict[str, Any] = {
            "span_id": span_id,
            "trace_id": self.trace_id,
            "parent_span_id": parent_span_id,
            "request_id": self.request_id,
            "operation_name": operation_name,
            "start_time_utc": start_dt.isoformat(),
            "end_time_utc": start_dt.isoformat(),
            "duration_ms": 0.0,
            "status": "OK",
            "error_details": None,
        }

        self._span_stack.append(span_id)
        with self._tracer.start_as_current_span(operation_name) as otel_span:
            otel_span.set_attribute("rag.request_id", self.request_id)
            otel_span.set_attribute("rag.trace_id", self.trace_id)
            otel_span.set_attribute("rag.span_id", span_id)
            if attributes:
                for key, value in attributes.items():
                    if value is not None:
                        otel_span.set_attribute(key, value)
            try:
                yield span_record
            except Exception as error:
                redacted = redact_sensitive_text(f"{type(error).__name__}: {error}")
                span_record["status"] = "ERROR"
                span_record["error_details"] = redacted
                otel_span.set_status(Status(StatusCode.ERROR, redacted or "error"))
                raise
            finally:
                duration_ms = round((time.perf_counter() - start_perf) * 1000.0, 2)
                span_record["end_time_utc"] = datetime.now(timezone.utc).isoformat()
                span_record["duration_ms"] = duration_ms
                self.spans.append(span_record)
                if self._span_stack and self._span_stack[-1] == span_id:
                    self._span_stack.pop()

    def record_completed_span(
        self,
        operation_name: str,
        duration_ms: float,
        status: str = "OK",
        error_details: Optional[str] = None,
        parent_span_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record a span whose timing was measured externally (e.g., auth dependency)."""
        now_iso = datetime.now(timezone.utc).isoformat()
        span_record = {
            "span_id": uuid.uuid4().hex[:16],
            "trace_id": self.trace_id,
            "parent_span_id": parent_span_id or self.current_parent_span_id,
            "request_id": self.request_id,
            "operation_name": operation_name,
            "start_time_utc": now_iso,
            "end_time_utc": now_iso,
            "duration_ms": round(max(0.0, float(duration_ms)), 2),
            "status": status,
            "error_details": redact_sensitive_text(error_details),
        }
        self.spans.append(span_record)
        return span_record


def set_trace_collector(collector: Optional[RequestTraceCollector]) -> None:
    _trace_collector_var.set(collector)


def get_trace_collector() -> Optional[RequestTraceCollector]:
    return _trace_collector_var.get()
