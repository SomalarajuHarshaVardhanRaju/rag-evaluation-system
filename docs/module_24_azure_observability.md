# Module 24: Azure Observability, Monitoring & Alerting

## Architecture

```mermaid
flowchart LR
    API["rag-api (FastAPI + OTel)"] --> Redact["PrivacyRedactingSpanProcessor"]
    Redact --> Batch["BatchSpanProcessor"]
    Batch -->|"Optional when connection string set"| AI["Azure Application Insights"]
    API --> LocalDB["Local SQLite Observability DB"]
    API --> Prom["GET /metrics (Prometheus)"]
    AI --> LAW["Log Analytics Workspace (30d retention)"]
    API --> LAW
    UI["rag-ui (Streamlit)"] --> LAW
    LAW --> Alerts["Azure Monitor Alert Rules (6 rules)"]
    Alerts --> AG["Action Group (parameterized email/webhook)"]
    LAW --> WB["Azure Monitor Workbook"]
```

- **Local observability remains fully intact:** When `APPLICATIONINSIGHTS_CONNECTION_STRING` is unset (or `AZURE_MONITOR_ENABLED=false`), `src/tracing.py` runs exclusively with the local SQLite store, JSON logs, and Prometheus `/metrics` endpoint.
- **Zero circular dependencies in Bicep:** `infra/azure/main.bicep` creates `logAnalytics` and `appInsights`, injects the connection string into `rag-api`, and invokes modular `infra/azure/monitoring.bicep` for the Action Group and all alert rules.
- **Zero sensitive data exported:** `PrivacyRedactingSpanProcessor` strips forbidden attribute markers (`prompt`, `question`, `answer`, `api_key`, `authorization`, `secret`, `password`, `document_content`, `retrieved_document`) and masks secrets inside string values before export.

## Alert Rules & Default Thresholds (`infra/azure/monitoring.bicep`)

| Alert | Resource Type | Default Threshold | Window | Severity |
|---|---|---|---|---|
| HTTP 5xx error rate | Scheduled Query (`AppRequests`) | `> 5%` | 5 min | 1 (Error) |
| High API latency (P95) | Scheduled Query (`AppRequests`) | `> 3000 ms` | 5 min (2 periods) | 2 (Warning) |
| Container restarts (`rag-api`) | Metric Alert (`RestartCount`) | `> 2` | 15 min | 1 (Error) |
| API availability failures | Scheduled Query (`/health`, `/ready`) | Any failed or missing probe | 5 min | 0 (Critical) |
| CPU & memory utilization | Metric Alerts (`UsageNanoCores`, `WorkingSetBytes`) | `> 80%` (relative to 0.5 vCPU / 1Gi) | 10 min | 2 (Warning) |
| Gemini dependency failures | Scheduled Query (`AppDependencies`) | `>= 3` failures | 5 min | 1 (Error) |

### Configurable Notifications (No Hardcoded Emails)

Pass notification targets at deployment time:

```powershell
az deployment group create `
  --resource-group $RG `
  --template-file infra/azure/main.bicep `
  --parameters infra/azure/parameters.prod.json `
  --parameters imageTag=$SHA `
  --parameters 'alertEmailReceivers=["ops@example.com"]'
```

## Collected vs. Additional Instrumentation Matrix

| Metric / Signal | Azure Application Insights / Log Analytics | Local SQLite / Prometheus / Streamlit |
|---|---|---|
| API availability (`/health`, `/ready`) | Collected | Collected |
| Request volume & status codes | Collected (`AppRequests`) | Collected |
| P50 / P95 / P99 latency | Collected (`AppRequests`) | Collected |
| Exceptions & stack metadata (sanitized) | Collected (`AppExceptions`) | Collected |
| Request correlation (`rag.request_id`) | Collected (span attribute) | Collected |
| Gemini dependency calls (`llm_generation`) | Collected (`AppDependencies`) | Collected |
| Container restarts, CPU, memory | Collected (Container Apps platform metrics) | N/A |
| Token usage (`input` / `output` / `actual` vs `estimated`) | Requires custom OTel meter export | **Collected today** |
| Estimated USD cost (`config/pricing.json`) | Requires custom OTel meter export | **Collected today** |
| RAGAS quality scores (`0.9621` baseline) | Requires scheduled export / custom log | **Collected today** |

## KQL Queries & Azure Workbook

- **KQL Query Pack:** [infra/azure/kql/queries.kql](file:///c:/Users/Harsha/rag-evaluation-system/infra/azure/kql/queries.kql) — API request analysis, latency percentiles, exception summary, end-to-end `rag.request_id` correlation, Gemini dependency health, and JSON console errors.
- **Workbook Template:** [infra/azure/workbook.rag-observability.json](file:///c:/Users/Harsha/rag-evaluation-system/infra/azure/workbook.rag-observability.json) — Import in Azure Portal under **Application Insights → Workbooks → New → Advanced Editor (`</>`)** and paste the JSON.

## Cost Controls

- **Sampling:** Set `appInsightsSamplingPercentage` in Bicep (e.g., `25`–`50`% in high-volume prod) and/or `OTEL_SAMPLING_RATIO` (`0.0`–`1.0`) in `.env`.
- **Retention:** Defaults to the minimum `30` days (`appInsightsRetentionInDays: 30`) on both Log Analytics and Application Insights.
- **Alert evaluation:** Uses `PT5M`–`PT15M` windows to avoid excessive query rule costs.
- **Local toggle:** Set `AZURE_MONITOR_ENABLED=false` during local dev to avoid sending telemetry to Azure.

## Troubleshooting

- **No traces appearing in Application Insights:**
  1. Confirm `azure-monitor-opentelemetry-exporter` is installed in the container image (`requirements.txt`).
  2. Verify `AZURE_MONITOR_ENABLED=true` and `APPLICATIONINSIGHTS_CONNECTION_STRING` is non-empty.
  3. Allow 2–5 minutes for ingestion latency in workspace-based Application Insights.
- **Alerts not delivering emails:** Verify `alertEmailReceivers` was passed during Bicep deployment and confirm the Azure Action Group email opt-in link was clicked.
- **High Log Analytics bill:** Lower `appInsightsSamplingPercentage` or `OTEL_SAMPLING_RATIO` and set a daily cap in the Log Analytics Workspace (**Usage and estimated costs → Daily cap**).
