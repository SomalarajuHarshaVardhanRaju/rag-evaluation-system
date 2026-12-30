# Module 25: Production Readiness, SLOs & Disaster Recovery

## 1. Service Level Indicators (SLIs) & SLO Targets

Configured declaratively in [config/slos.json](file:///c:/Users/Harsha/rag-evaluation-system/config/slos.json) (default rolling window: **30 days**):

| SLI | Target | Comparator | Source |
|---|---:|---|---|
| `api_availability` | `99.5%` | `>=` | Non-5xx HTTP requests / total requests (`requests` table) |
| `http_5xx_error_rate` | `0.5%` | `<=` | HTTP 5xx requests / total requests (`requests` table) |
| `p95_request_latency_ms` | `3000 ms` | `<=` | P95 `total_latency_ms` across `/api/v1/*` |
| `rag_response_success_rate` | `99.0%` | `>=` | HTTP `200` on `/api/v1/query` & `/api/v1/chat` |
| `gemini_dependency_success_rate` | `99.0%` | `>=` | `status == 'OK'` on `llm_generation` spans (`trace_spans`) |

Run locally:

```powershell
python -m src.slo_engine
python -m src.slo_engine --json --window-days 7
```

**No-fabrication rule:** When no matching telemetry exists, `src/slo_engine.py` reports `status: "NO_DATA"` and `actual: null` (never invents 100% uptime).

## 2. Error Budget Methodology

For ratio-based SLIs:
- For `>=` targets (e.g. `99.5%` availability): `error_budget_total = 1.0 - target` (`0.5%`).
  `error_budget_consumed_pct = ((1.0 - actual) / error_budget_total) * 100`.
- For `<=` targets (e.g. `0.5%` 5xx rate): `error_budget_total = target` (`0.5%`).
  `error_budget_consumed_pct = (actual / error_budget_total) * 100`.
- `error_budget_remaining_pct = max(0, 100 - consumed_pct)`.
- When consumed exceeds `100%`, the SLO enters **`BREACH`**: freeze non-critical feature releases and prioritize reliability fixes.

## 3. Release Readiness Checker

`src/release_readiness.py` checks:
1. Automated test results (`test-results/pytest-junit.xml`)
2. RAGAS quality regression gate (`reports/optimized_ragas_evaluation_report.json`)
3. Required environment variables (`GOOGLE_API_KEY`, `RAG_API_KEY` — names only, never values)
4. Security scan report (`security-reports/pip-audit.json`, optional if absent)
5. SLO compliance (`NO_DATA` = unavailable, `BREACH` = fail)
6. Live API `/health` and `/ready` probes (optional via `--api-url`)
7. Built Docker images (`rag-evaluation-api:ci`, `rag-evaluation-ui:ci`, optional via `--skip-docker`)

```powershell
python -m src.release_readiness
python -m src.release_readiness --json --skip-docker
```

## 4. Backup & Restore Strategy (`src/backup_restore.py`)

**Included assets:**
- `data/chroma_db/` (persistent ChromaDB vector store)
- `data/observability.db` / `data/observability/observability.db` (SQLite online backup snapshot)
- `reports/*.json`, `reports/*.csv` (evaluation artifacts)
- `config/*.json`, `config/*.yaml` (non-secret configuration)

**Explicitly excluded:** `.env`, `.env.*`, `*.pem`, `*.key`, `secrets/`, logs, and `api_feedback.jsonl`.

**Consistency notes:**
- **SQLite:** Uses Python's `sqlite3.Connection.backup()` online backup API so backups capture a consistent WAL snapshot without copying partial `-wal`/`-shm` files.
- **ChromaDB:** Chroma writes metadata to `chroma.sqlite3` (snapshotted via online backup API) and HNSW segment files. For strict cross-file point-in-time consistency on busy production nodes, pause ingestion writes during backup or take an Azure Files share snapshot.

```powershell
# Create verified timestamped backup
python -m src.backup_restore backup

# Verify SHA-256 checksums in backup manifest
python -m src.backup_restore verify --backup-dir backups/rag_backup_<STAMP>

# Restore (explicit --confirm-overwrite REQUIRED)
python -m src.backup_restore restore --backup-dir backups/rag_backup_<STAMP> --confirm-overwrite
```

## 5. RPO & RTO Assumptions

These are **target assumptions** for the single-node / Azure Files architecture (not yet load-tested in live Azure):
- **RPO (Recovery Point Objective):** `24 hours` with daily automated backups / Azure Files snapshots (can tighten to `1 hour` with hourly snapshots or PostgreSQL point-in-time restore).
- **RTO (Recovery Time Objective):** `15–30 minutes` for Container Apps revision rollback (`scripts/rollback_azure.py`); `30–60 minutes` for full ChromaDB + SQLite restore from backup.

## 6. Deployment Rollback (`scripts/rollback_azure.py`)

Rollback is **never automatic** and runs in **dry-run mode by default**:

```powershell
# 1. Inspect available revisions (never guess!)
az containerapp revision list --name rag-api --resource-group rg-rag-eval-prod -o table

# 2. Preview rollback commands (dry-run)
python scripts/rollback_azure.py `
  --resource-group rg-rag-eval-prod `
  --app-name rag-api `
  --target-revision rag-api--sha-<PREV_SHA> `
  --deactivate-revision rag-api--sha-<BAD_SHA>

# 3. Execute ONLY with explicit --execute AND --confirm
python scripts/rollback_azure.py `
  --resource-group rg-rag-eval-prod `
  --app-name rag-api `
  --target-revision rag-api--sha-<PREV_SHA> `
  --deactivate-revision rag-api--sha-<BAD_SHA> `
  --health-url "https://<reachable-health-url>" `
  --execute --confirm
```

Every revision references an immutable Git commit SHA image tag — `latest` is never used.

## 7. Incident Response Checklist

1. **Detect & Triage:** Confirm alert from Azure Monitor / Prometheus / SLO engine (`python -m src.slo_engine`). Check `GET /health` and `GET /ready`.
2. **Mitigate Fast:**
   - If caused by a recent release → roll back using `scripts/rollback_azure.py`.
   - If Gemini is degraded → verify circuit breaker state (`HTTP 503`, `Retry-After`) in logs / `ContainerAppConsoleLogs_CL`.
3. **Correlate Logs & Traces:** Query `infra/azure/kql/queries.kql` by `rag.request_id` (`X-Request-ID` header).
4. **Restore Data (if corrupted):** Verify latest backup checksums first, pause writes, then restore with `--confirm-overwrite`.
5. **Verify Recovery:** Run `scripts/smoke_test_deployment.py` and confirm SLIs return within target.
6. **Post-Incident Review:** Record root cause, error budget impact, and add a regression test or threshold alert before closing.

## 8. Operational Limitations

- **Untested on live Azure:** Disaster recovery, Azure Files snapshots, and revision rollback scripts have been validated locally with offline unit tests—not yet executed against a live Azure subscription.
- **SQLite single-writer limit:** `rag-api` must remain at `1` replica while using SQLite over SMB/Azure Files. Migrate to Azure Database for PostgreSQL + Redis for multi-replica HA.
- **Local in-memory state:** Rate limiter and circuit breaker counters reset on container restart and are per-process.
- **Evaluation cadence:** RAGAS regression gate currently validates saved offline reports (`0.9621` baseline); schedule live evaluation runs periodically as documents or models change.
