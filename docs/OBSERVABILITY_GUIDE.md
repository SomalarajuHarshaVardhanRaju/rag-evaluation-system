# Observability, Tracing & Cost Analytics Guide (Module 19)

This guide covers configuration, running, inspecting traces/metrics, updating model pricing, and troubleshooting the Module 19 observability layer.

## 1. Configuration (`.env` and `config/pricing.json`)

Copy `.env.example` or add these settings to your local `.env` (never commit real API keys):

| Variable | Default | Description |
|---|---|---|
| `OBSERVABILITY_ENABLED` | `true` | Persist request analytics, traces, tokens, and costs to SQLite |
| `OBSERVABILITY_DB_PATH` | `data/observability.db` | Path to the SQLite observability database |
| `OTEL_ENABLED` | `true` | Enable OpenTelemetry tracing and FastAPI instrumentation |
| `OTEL_SERVICE_NAME` | `rag-evaluation-api` | OpenTelemetry `service.name` resource attribute |
| `PROMETHEUS_ENABLED` | `true` | Enable the `GET /metrics` Prometheus exposition endpoint |
| `PRICING_CONFIG_PATH` | `config/pricing.json` | JSON file defining per-model rates (USD per 1M tokens) |
| `GEMINI_INPUT_PRICE_PER_1M_TOKENS` | *(empty)* | Optional env override for Gemini input token rate |
| `GEMINI_OUTPUT_PRICE_PER_1M_TOKENS` | *(empty)* | Optional env override for Gemini output token rate |

### Updating LLM Pricing

Rates are intentionally left as `null` in `config/pricing.json` until you configure your active billing rates so costs are **never fabricated**:

```json
{
  "currency": "USD",
  "models": {
    "gemini-3.5-flash-lite": {
      "provider": "google",
      "input_price_per_1m_tokens": 0.10,
      "output_price_per_1m_tokens": 0.40
    }
  }
}
```

Precedence:
1. `GEMINI_INPUT_PRICE_PER_1M_TOKENS` / `GEMINI_OUTPUT_PRICE_PER_1M_TOKENS` environment variables.
2. Per-model entry in `config/pricing.json`.
3. Unconfigured (`total_cost_usd = null`, `pricing_configured = 0`).

## 2. Running the Stack

```powershell
cd C:\Users\Harsha\rag-evaluation-system
.\venv\Scripts\Activate.ps1

# 1. Start the observed FastAPI service
uvicorn src.api:app --host 0.0.0.0 --port 8000 --reload

# 2. Check Prometheus metrics
Invoke-RestMethod http://127.0.0.1:8000/metrics

# 3. Launch the Unified RAG Quality + Observability Dashboard
streamlit run src/dashboard.py
```

## 3. Metrics Reference (`GET /metrics`)

| Metric | Type | Labels | Description |
|---|---|---|---|
| `rag_requests_total` | Counter | `endpoint`, `method`, `status_code` | Total HTTP requests |
| `rag_request_errors_total` | Counter | `endpoint`, `error_type` | Failed requests by error category |
| `rag_api_latency_ms` | Histogram | `endpoint` | End-to-end API latency (ms) |
| `rag_stage_latency_ms` | Histogram | `stage` | Stage timings (`retrieval`, `reranking`, `context_building`, `llm_generation`, `total`) |
| `rag_tokens_total` | Counter | `model`, `token_type`, `token_source` | Tokens consumed (`actual` vs `estimated`) |
| `rag_estimated_cost_usd_total` | Counter | `model` | Cumulative estimated cost (only when pricing is configured) |
| `rag_requests_per_minute` | Gauge | — | Requests observed in the last 60 seconds |
| `rag_error_rate_ratio` | Gauge | — | Failed requests / total requests |
| `rag_latency_summary_ms` | Gauge | `stat` (`avg`, `p50`, `p95`, `p99`) | Latency summary percentiles |

No API keys, prompts, answers, document text, or PII are ever placed in metric labels.

## 4. Token Usage & Cost Calculation

1. **Actual tokens preferred:** Reads `usage_metadata` / `response_metadata` returned by Gemini (`token_source = "actual"`).
2. **Transparent fallback:** If a provider response omits usage metadata, `src/cost_analytics.py` estimates counts with `tiktoken` (`cl100k_base`) and marks `token_source = "estimated"`.
3. **Cost formula:**
   `cost = (input_tokens / 1_000_000) * input_price_per_1m + (output_tokens / 1_000_000) * output_price_per_1m`.

## 5. Trace Inspection

Every API response returns both:
- `X-Request-ID` — correlates logs, SQLite tables, API response JSON, and feedback records.
- `X-Trace-ID` — links the full span waterfall: `api_request` → `authentication` → `query_processing` → `hybrid_retrieval` → `reranking` → `context_construction` → `llm_generation` → `response_formatting`.

Inspect traces visually in `streamlit run src/dashboard.py` under **Recent Request Traces**, or query SQLite directly:

```powershell
.\venv\Scripts\python.exe -c "from src.observability_db import get_observability_db; db=get_observability_db(); print(db.get_recent_traces(limit=5))"
```

## 6. Troubleshooting

- **`Total Estimated Cost` shows `Unconfigured`:** Set `input_price_per_1m_tokens` and `output_price_per_1m_tokens` in `config/pricing.json` or set the `GEMINI_*_PRICE_PER_1M_TOKENS` env vars.
- **Dashboard shows no telemetry yet:** Run `uvicorn src.api:app` and send at least one request to `/api/v1/query`, `/api/v1/chat`, or `/api/v1/feedback` so `data/observability.db` is populated.
- **`/metrics` returns `404`:** Ensure `PROMETHEUS_ENABLED=true` in `.env`.
- **SQLite locked warnings under high write concurrency:** `ObservabilityDB` uses WAL mode and a threading lock; for multi-node production deployments, migrate storage to PostgreSQL + managed Prometheus/Grafana + Tempo/Jaeger.
