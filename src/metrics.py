"""
Module 19: Prometheus-Compatible Metrics Registry & Exposition.

Strictly excludes API keys, prompts, document contents, and PII from labels.
"""

from __future__ import annotations

from typing import Optional, Tuple

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# Dedicated registry avoids global duplicate-collector errors across test reloads
REGISTRY = CollectorRegistry(auto_describe=True)

_LATENCY_BUCKETS_MS = (5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000)

REQUESTS_TOTAL = Counter(
    "rag_requests_total",
    "Total HTTP requests handled by the RAG API.",
    ["endpoint", "method", "status_code"],
    registry=REGISTRY,
)

REQUEST_ERRORS_TOTAL = Counter(
    "rag_request_errors_total",
    "Total failed RAG API requests grouped by low-cardinality error type.",
    ["endpoint", "error_type"],
    registry=REGISTRY,
)

API_LATENCY_MS = Histogram(
    "rag_api_latency_ms",
    "End-to-end API request latency in milliseconds.",
    ["endpoint"],
    buckets=_LATENCY_BUCKETS_MS,
    registry=REGISTRY,
)

STAGE_LATENCY_MS = Histogram(
    "rag_stage_latency_ms",
    "Latency of individual RAG pipeline stages in milliseconds.",
    ["stage"],
    buckets=_LATENCY_BUCKETS_MS,
    registry=REGISTRY,
)

TOKENS_TOTAL = Counter(
    "rag_tokens_total",
    "Total LLM tokens consumed by model, token type, and source (actual/estimated).",
    ["model", "token_type", "token_source"],
    registry=REGISTRY,
)

ESTIMATED_COST_USD_TOTAL = Counter(
    "rag_estimated_cost_usd_total",
    "Cumulative estimated LLM cost in USD by model (only when pricing is configured).",
    ["model"],
    registry=REGISTRY,
)

REQUESTS_PER_MINUTE = Gauge(
    "rag_requests_per_minute",
    "Observed requests per minute over the last 60 seconds.",
    registry=REGISTRY,
)

ERROR_RATE_RATIO = Gauge(
    "rag_error_rate_ratio",
    "Ratio of failed requests to total requests (0.0 to 1.0).",
    registry=REGISTRY,
)

LATENCY_SUMMARY_MS = Gauge(
    "rag_latency_summary_ms",
    "Summary API latency metrics in milliseconds (avg, p50, p95, p99).",
    ["stat"],
    registry=REGISTRY,
)


def record_http_metric(
    endpoint: str,
    method: str,
    status_code: int,
    latency_ms: float,
    error_type: Optional[str] = None,
) -> None:
    """Update HTTP request count, error count, and latency histogram."""
    REQUESTS_TOTAL.labels(
        endpoint=endpoint,
        method=method.upper(),
        status_code=str(status_code),
    ).inc()
    API_LATENCY_MS.labels(endpoint=endpoint).observe(max(0.0, float(latency_ms)))

    if status_code >= 400 or error_type:
        REQUEST_ERRORS_TOTAL.labels(
            endpoint=endpoint,
            error_type=error_type or f"http_{status_code}",
        ).inc()


def record_stage_latency(stage: str, latency_ms: Optional[float]) -> None:
    """Record latency for one pipeline stage (`retrieval`, `reranking`, `context`, `llm`, `total`)."""
    if latency_ms is None:
        return
    STAGE_LATENCY_MS.labels(stage=stage).observe(max(0.0, float(latency_ms)))


def record_token_metrics(
    model: str,
    input_tokens: int,
    output_tokens: int,
    token_source: str,
) -> None:
    """Increment input/output token counters without exposing prompt contents."""
    TOKENS_TOTAL.labels(
        model=model,
        token_type="input",
        token_source=token_source,
    ).inc(max(0, int(input_tokens)))
    TOKENS_TOTAL.labels(
        model=model,
        token_type="output",
        token_source=token_source,
    ).inc(max(0, int(output_tokens)))


def record_cost_metric(model: str, total_cost_usd: Optional[float]) -> None:
    """Increment cumulative cost counter when pricing is configured."""
    if total_cost_usd is None or total_cost_usd < 0:
        return
    ESTIMATED_COST_USD_TOTAL.labels(model=model).inc(float(total_cost_usd))


def refresh_summary_gauges(summary: dict) -> None:
    """Update aggregate RPM, error rate, and percentile gauges from SQLite stats."""
    REQUESTS_PER_MINUTE.set(float(summary.get("requests_per_minute", 0)))
    ERROR_RATE_RATIO.set(float(summary.get("error_rate", 0.0)))

    for stat_name, key in (
        ("avg", "avg_latency_ms"),
        ("p50", "p50_latency_ms"),
        ("p95", "p95_latency_ms"),
        ("p99", "p99_latency_ms"),
    ):
        value = summary.get(key)
        if value is not None:
            LATENCY_SUMMARY_MS.labels(stat=stat_name).set(float(value))


def render_prometheus_metrics() -> Tuple[bytes, str]:
    """Serialize metrics in standard Prometheus exposition text format."""
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
