# Module 50: Production Capstone — Enterprise RAG Evaluation Platform

## Final System Architecture

```mermaid
flowchart TB
    User["Users / Admins"] --> UI["Streamlit UI + Admin Console (app.py, src/dashboard.py, pages/admin_dashboard.py)"]
    User --> API["FastAPI Gateway (src/api.py: /api/v1/* & /api/v2/*)"]
    API --> Auth["Security Layer: API Key Auth, HS256 JWT/RBAC, Rate Limits, Guardrails"]
    Auth --> Orch["Orchestration: Hybrid RAG, Advanced RAG, Agentic LangGraph, Multi-Agent, MCP"]
    Orch --> Ret["Retrieval: ChromaDB Dense + BM25 + RRF + Reranker + KG-RAG + GraphRAG + Multimodal"]
    Orch --> SQL["Text-to-SQL (Read-Only SQLite)"]
    Orch --> Cache["Semantic Cache (Tenant-Isolated, Redis Optional)"]
    Orch --> LLM["Resilient Gemini Client (Timeout, Retry Backoff, Circuit Breaker)"]
    API --> Obs["Observability: OpenTelemetry, App Insights, Prometheus /metrics, SLO Engine"]
    Obs --> Store["Telemetry: SQLite (default) / PostgreSQL (SQLAlchemy + migrations)"]
    Obs --> DR["DR: Verified Checksum Backups & Confirmed Revision Rollback"]
```

## End-to-End Request Workflow

```mermaid
sequenceDiagram
    participant C as Client
    participant A as FastAPI
    participant G as Guardrails & Cache
    participant R as Hybrid/Agentic RAG
    participant L as Resilient Gemini
    participant O as Observability & SLOs

    C->>A: Request (X-API-Key / Bearer)
    A->>G: Auth, Rate Limit, Input Validation, PII/Injection Check
    G->>G: Semantic Cache lookup (tenant + session scoped)
    alt Cache Miss
        G->>R: Retrieve (Hybrid BM25+Dense+RRF+Rerank / Graph / Agentic)
        R->>L: Framed <retrieved_documents> prompt (retry + circuit breaker)
        L-->>G: Grounded answer + token usage
    end
    G-->>C: Response (citations, latencies, request_id, trace_id)
    A->>O: OTel spans, SQLite/Postgres telemetry, Prometheus, Cost, SLOs
```

## Complete Module Catalog (Modules 25–50)

| Module | File(s) | Purpose |
|---|---|---|
| 25 | `config/slos.json`, `src/slo_engine.py`, `src/release_readiness.py`, `src/backup_restore.py`, `scripts/rollback_azure.py` | SLOs, error budgets, release readiness, checksum backups, safe rollback |
| 26 | `src/advanced_rag.py` | Query rewrite, multi-query, decomposition, parent-child, metadata filter, adaptive strategy |
| 27 | `src/advanced_evaluation.py` | Hit@K, MRR, NDCG@K, hallucination detector, experiments, CSV/JSON/HTML reports |
| 28 | `src/hybrid_optimizer.py` | BM25/RRF/Top-K grid search & latency profiling |
| 29 | `src/ingestion_platform.py` | PDF/DOCX/TXT/MD/CSV/HTML parsing, semantic chunking, versioning, SQLite registry |
| 30 | `src/vector_db_optimizer.py` | ChromaDB collection stats, embedding validation, similarity analysis, snapshots |
| 31 | `src/agentic_rag.py` | LangGraph stateful Agentic RAG with verification loop, checkpointing & HITL flag |
| 32 | `src/mcp_server.py` | JSON-RPC 2.0 MCP server/client with RBAC permissions & 5 RAG tools |
| 33 | `src/multi_agent.py` | 6-agent LangGraph system (Planner, Research, Retrieval, Analysis, Evaluator, Response) |
| 34 | `src/memory_system.py` | SQLite short/long-term memory with tenant/session isolation & TTL |
| 35 | `src/guardrails.py` | PII redaction, toxicity/topic checks, prompt-injection & citation validation |
| 36 | `src/model_registry.py` | Model registry, benchmark ranking, SFT dataset prep & LoRA config generator |
| 37 | `src/cost_optimizer.py` | Token budgets, model routing, context compression & optimization tips |
| 38 | `src/enterprise_auth.py` | Stdlib HS256 JWT, RBAC (`admin`/`user`/`readonly`), tenant isolation, Entra ID prep |
| 39 | `src/load_testing.py`, `tests/locustfile.py` | Concurrent P50/P95/P99 load runner & Locust user scenarios |
| 40 | `pages/admin_dashboard.py` | Unified Enterprise GenAI Admin Console (7 tabs) |
| 41 | `src/knowledge_graph_rag.py` | NetworkX entity/relation extraction, multi-hop retrieval & JSON persistence |
| 42 | `src/graph_rag.py` | Community detection, summaries, global/local search & paradigm comparison |
| 43 | `src/multimodal_rag.py` | Text/PDF/table/image/audio ingestion & modality-aware retrieval |
| 44 | `src/text_to_sql.py` | Read-only SQLite Text-to-SQL with strict SQL validation & audit log |
| 45 | `src/prompt_optimizer.py` | Versioned prompt registry, gated promotion, suggestions & rollback |
| 46 | `src/llm_judge.py` | Rubric scoring, pairwise comparison & human-judge calibration |
| 47 | `src/red_team.py` | 10-category defensive AI red-teaming suite & risk scoring |
| 48 | `src/semantic_cache.py` | Tenant-isolated exact/semantic cache with TTL & optional Redis client |
| 49 | `src/postgres_telemetry.py`, `migrations/001_telemetry_schema.sql` | SQLAlchemy 2.0 SQLite/PostgreSQL telemetry store, pooling & migration script |
| 50 | `src/enterprise_api.py`, `docs/module_50_enterprise_capstone.md` | Unified `/api/v2/*` enterprise router & final capstone docs |

## Starting & Accessing the Platform

```powershell
cd C:\Users\Harsha\rag-evaluation-system
.\venv\Scripts\Activate.ps1

# FastAPI backend (/api/v1/* + /api/v2/* + /health + /ready + /metrics + /docs)
uvicorn src.api:app --host 0.0.0.0 --port 8000 --reload

# Streamlit Chat + Observability Dashboard
streamlit run app.py

# Enterprise Admin Console
streamlit run pages/admin_dashboard.py

# RAGAS Quality + SLO Dashboard
streamlit run src/dashboard.py

# Optional Docker Compose (with optional PostgreSQL profile)
docker compose up --build -d
docker compose --profile postgres up -d
```

- FastAPI Docs: `http://localhost:8000/docs`
- Health / Ready / Metrics: `http://localhost:8000/health` | `/ready` | `/metrics`
- Streamlit UI: `http://localhost:8501`

## Honest Limitations & External Service Notes

- **Cloud & GPU execution:** Azure provisioning (Modules 23–24), remote GitHub Actions (Module 22), LoRA GPU training (Module 36), live Redis server (Module 48), and live PostgreSQL server (Module 49) are prepared declaratively and locally tested with zero paid cloud calls.
- **SQLite single-writer limit:** Keep `rag-api` at `1` replica on SQLite/Azure Files until pointing `TELEMETRY_DATABASE_URL` at PostgreSQL.
- **Optional external SDKs:** `locust`, `redis`, `psycopg`, `pytesseract`, and `azure-monitor-opentelemetry-exporter` (added to `requirements.txt` for Docker) are cleanly abstracted so all offline tests pass with zero cloud/GPU dependencies.
