# Observability, Tracing & Cost Analytics — Architecture (Module 19)

## High-Level Architecture

```mermaid
flowchart TD
    Req["HTTP Request"] --> OTel["OpenTelemetry FastAPI Instrumentor"]
    OTel --> MW["Request ID + TraceCollector Middleware"]
    MW --> Spans["Span Lifecycle Recorder (src/tracing.py)"]
    MW --> Auth["authentication span (src/api_auth.py)"]
    Auth --> QP["query_processing span"]
    QP --> Ret["hybrid_retrieval + reranking spans (src/retriever.py)"]
    Ret --> Ctx["context_construction span"]
    Ctx --> LLM["llm_generation span (Gemini)"]
    LLM --> Fmt["response_formatting span"]
    LLM --> Tok["Token Tracker (src/cost_analytics.py)"]
    Tok --> Cost["Cost Calculator (config/pricing.json)"]
    Spans --> DB["SQLite Analytics Store (data/observability.db)"]
    Tok --> DB
    Cost --> DB
    Spans --> Prom["Prometheus Registry (src/metrics.py)"]
    Tok --> Prom
    Cost --> Prom
    DB --> Dash["Streamlit Dashboard (src/dashboard.py)"]
    Prom --> Metrics["GET /metrics"]
```

## Module Responsibilities

- **`src/observability_config.py`:** Centralized settings from env vars and `config/pricing.json`.
- **`src/tracing.py`:** OpenTelemetry `TracerProvider`, FastAPI auto-instrumentation, async-safe `RequestTraceCollector` (`ContextVar`), and regex secret redaction for error strings.
- **`src/cost_analytics.py`:** Actual-first Gemini token extraction with explicit `tiktoken` fallback tagging (`actual` / `estimated`) and configurable USD cost computation.
- **`src/observability_db.py`:** Thread-safe SQLite store (WAL mode) with four indexed tables: `requests`, `trace_spans`, `token_usage`, `cost_analytics`.
- **`src/metrics.py`:** Dedicated Prometheus `CollectorRegistry` exposing counters, stage histograms, RPM, error rate, and P50/P95/P99 latency gauges without high-cardinality or sensitive labels.
- **`src/retriever.py`:** Exposes `retrieve_with_timings()` so hybrid retrieval (`dense + BM25 + RRF`) and local reranking are timed separately with zero duplicated code.
- **`src/api.py`:** Integrates tracing, persistence, and metrics into `/api/v1/query`, `/api/v1/chat`, and `/api/v1/feedback`, plus `GET /metrics`.
- **`src/dashboard.py`:** Extends the existing RAGAS dashboard with date-filtered live KPIs, time-series charts, cost breakdown, error distribution, stage latency breakdown, and span waterfall inspection.

## Security & Privacy Guarantees

1. **No sensitive data in SQLite:** `requests` stores `question_length`, `top_k`, and `source_count` — never raw prompts, answers, documents, or API keys.
2. **Secret redaction in spans:** `redact_sensitive_text()` masks `Bearer ...` headers, `AIza...` keys, and `api_key=...`/`secret=...`/`password=...`/`token=...` patterns before persisting error details.
3. **Low-cardinality safe Prometheus labels:** Only `endpoint`, `method`, `status_code`, `model`, `stage`, `error_type`, `token_type`, `token_source`, and `stat` are used as labels.
4. **No fabricated prices or tokens:** Missing provider token counts are explicitly tagged `token_source = "estimated"`, and unconfigured model prices store `total_cost_usd = NULL` with `pricing_configured = 0`.
