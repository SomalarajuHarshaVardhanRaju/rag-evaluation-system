# Frontend-to-Backend API Mapping (`RAG Intelligence`)

This document maps every React page in `frontend/src/pages/` to the real FastAPI endpoints implemented in `src/api.py` and `src/enterprise_api.py`. Zero mock APIs are used.

| Frontend Page | Route | Backend Endpoints | Auth | Notes |
| --- | --- | --- | --- | --- |
| **Overview** | `/` | `GET /health`, `GET /ready`, `GET /api/v2/observability/summary`, `GET /api/v2/evaluation/history` | Mixed (`/health`, `/ready` public; `/api/v2/*` protected) | Displays live readiness, traffic volume, baseline vs optimized RAGAS comparison, and recent requests. |
| **AI Playground** | `/playground` | `POST /api/v1/query`, `POST /api/v1/chat`, `POST /api/v2/agentic/query`, `POST /api/v2/multi-agent/query`, `POST /api/v1/feedback` | Protected | Calls real RAG pipeline, LangGraph Agentic RAG, and Multi-Agent system. GraphRAG mode currently routes via `/api/v1/chat` with an explicit note. |
| **Knowledge Base** | `/knowledge-base` | `GET /api/v2/documents`, `POST /api/v2/documents/upload`, `DELETE /api/v2/documents/{source_file}` | Protected | Supports PDF, DOCX, TXT, MD, CSV, HTML ingestion with SHA-256 deduplication in ChromaDB. |
| **RAG Evaluation** | `/evaluation` | `GET /api/v2/evaluation/history`, `GET /api/v1/evaluation/latest` | Protected | Loads saved RAGAS reports (never hardcoded); supports CSV/JSON export. |
| **Agent Studio** | `/agents` | `POST /api/v2/agentic/query`, `POST /api/v2/multi-agent/query` | Protected | Visualizes workflow nodes, step durations, iterations, and verification status. |
| **Model Registry** | `/models` | `GET /api/v2/models` | Protected | Lists registered models, context windows, and active versioned prompt (no API keys exposed). |
| **Analytics & Cost** | `/analytics` | `GET /api/v2/observability/summary`, `GET /api/v2/cache/stats` | Protected | Shows token totals, estimated USD costs via `config/pricing.json`, cache hit rate, and recommendations. |
| **Observability** | `/observability` | `GET /api/v2/observability/summary`, `GET /api/v2/observability/traces/{request_id}`, `GET /api/v2/slos`, `GET /metrics` | Protected (`/metrics` public) | Displays P50/P95/P99 latency, error rate, SLO compliance, span waterfall, and raw Prometheus output. |
| **Security Center** | `/security` | `GET /api/v2/security/overview`, `POST /api/v2/guardrails/check`, `POST /api/v2/red-team/run` | Protected | Shows RBAC roles, Entra ID readiness, live guardrail tester, and 10-scenario Red-Team suite. |
| **Admin Settings** | `/settings` | `GET /api/v2/settings` | Protected | Zod-validated form seeded from non-secret runtime settings; server secrets stay in `.env` / Key Vault. |

## Authentication Model

- Protected endpoints require either `X-API-Key: <RAG_API_KEY>` or `Authorization: Bearer <token>`.
- The React frontend stores user-entered API keys **strictly in React memory** (`src/services/api.ts`), never in `localStorage`, `sessionStorage`, or source code.
- Configure `CORS_ALLOW_ORIGINS` on FastAPI if hosting the React UI on a custom origin (defaults allow `http://localhost:5173`, `http://127.0.0.1:5173`, `http://localhost:3000`, `http://127.0.0.1:3000`).
