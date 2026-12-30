# Enterprise Conversational RAG Evaluation System (Modules 1–50)

A production-oriented **Enterprise RAG Platform** built with **Python 3.10, FastAPI, Streamlit, Google Gemini (`gemini-3.5-flash-lite`), ChromaDB, Hybrid Search (BM25 + Dense + RRF + Reranking), LangGraph, NetworkX, SQLAlchemy, RAGAS 0.4.4, OpenTelemetry, Prometheus, Docker Compose, GitHub Actions, and Azure Container Apps (Bicep)**.

## CI/CD Status

[![RAG Evaluation System CI](https://github.com/<OWNER>/<REPO>/actions/workflows/ci.yml/badge.svg)](https://github.com/<OWNER>/<REPO>/actions/workflows/ci.yml)

> Replace `<OWNER>/<REPO>` with your GitHub repository path after pushing to GitHub.

## Key RAGAS Baseline vs. Optimized Metrics

| Metric | Baseline (Module 15) | Optimized (Module 16) |
|---|---:|---:|
| Faithfulness | 1.0000 | **1.0000** |
| Answer Relevancy | 0.7883 | **0.8899** |
| Context Precision | 0.4583 | **1.0000** |
| Context Recall | 0.8750 | **1.0000** |
| Answer Correctness | 0.7115 | **0.9208** |
| **Overall Score** | **0.7666** | **0.9621** |

## Platform Highlights (Modules 1–50)

- **Core & Advanced RAG (1–16, 26–30):** Multi-format ingestion (PDF/DOCX/TXT/MD/CSV/HTML), section-aware & semantic chunking, SHA-256 dedup, ChromaDB optimization, BM25 + Dense + RRF + local reranker, query rewriting, multi-query, decomposition, parent-child retrieval, hybrid parameter grid search.
- **Agents & Protocols (31–33):** LangGraph Agentic RAG with verification loop, JSON-RPC 2.0 MCP server/client with RBAC, 6-agent LangGraph orchestration.
- **Memory, Graphs & Multimodal (34, 41–43):** Tenant-isolated short/long-term memory with TTL, NetworkX Knowledge Graph RAG, GraphRAG community detection & global/local search, modality-aware ingestion & retrieval.
- **Evaluation, Models & AI Ops (15, 17, 27, 36–37, 45–46):** RAGAS 0.4.4, regression gate, custom Hit@K/MRR/NDCG/hallucination metrics, HTML/CSV/JSON reports, model registry & LoRA prep, token budgets & cost routing, prompt versioning & rollback, LLM-as-a-Judge & calibration.
- **Security & Enterprise Controls (18, 21, 35, 38, 44, 47–48):** Constant-time API key auth, HS256 JWT/RBAC/tenant isolation, Entra ID prep, rate limiting, prompt-injection defense, PII redaction, retry backoff + circuit breaker, read-only Text-to-SQL, 10-category red-team suite, tenant-isolated semantic cache (+ optional Redis).
- **Cloud, Observability & DR (19–25, 39–40, 49–50):** OpenTelemetry + Azure Application Insights exporter, Prometheus `/metrics`, SQLite + PostgreSQL/SQLAlchemy telemetry & migrations, SLO engine & error budgets, release readiness checker, checksummed backups & safe rollback, Docker Compose (+ optional Postgres profile), GitHub Actions CI & OIDC Azure CD, Bicep IaC, KQL & Azure Workbook, Enterprise Admin Console.

## Quick Start

```powershell
cd C:\Users\Harsha\rag-evaluation-system
.\venv\Scripts\Activate.ps1

Copy-Item .env.example .env  # Fill in GOOGLE_API_KEY and RAG_API_KEY

# Run all offline tests
pytest -v

# Run RAGAS quality regression gate
python -m src.regression_gate

# Start FastAPI API (/api/v1/* + /api/v2/* + /health + /ready + /metrics + /docs)
uvicorn src.api:app --host 0.0.0.0 --port 8000 --reload

# Start Streamlit UI + Observability Dashboard
streamlit run app.py

# Start Enterprise Admin Console
streamlit run pages/admin_dashboard.py

# Start Enterprise React UI (RAG Intelligence)
cd frontend
npm install
npm run dev

# Start with Docker Compose (FastAPI + Streamlit + React UI; optional PostgreSQL profile)
docker compose up --build -d
docker compose --profile postgres up -d
```

## Access URLs

- Enterprise React UI (`RAG Intelligence` — dev): `http://localhost:5173`
- Enterprise React UI (`RAG Intelligence` — Docker): `http://localhost:3000`
- FastAPI Swagger Docs: `http://localhost:8000/docs`
- Health / Ready / Metrics: `http://localhost:8000/health` | `/ready` | `/metrics`
- Streamlit UI: `http://localhost:8501`

## Documentation Index

- [docs/FRONTEND_API_MAPPING.md](docs/FRONTEND_API_MAPPING.md) — React UI (`RAG Intelligence`) to FastAPI Endpoint Mapping
- [docs/free_deployment_guide.md](docs/free_deployment_guide.md) — Phase 3 Free-Tier Deployment (Vercel Hobby + Google Cloud Run + Gemini Free Quota)
- [docs/azure_production_deployment.md](docs/azure_production_deployment.md) — Phase 2 Azure Production Deployment (React + FastAPI + Nginx + OIDC)
- [docs/module_50_enterprise_capstone.md](docs/module_50_enterprise_capstone.md) — Final Capstone Architecture & Module 25–50 Catalog
- [docs/module_25_production_readiness.md](docs/module_25_production_readiness.md) — SLOs, Error Budgets, Backup/Restore & DR
- [docs/module_24_azure_observability.md](docs/module_24_azure_observability.md) — Application Insights, Alerts, KQL & Workbook
- [docs/module_23_azure_deployment.md](docs/module_23_azure_deployment.md) — Azure Container Apps, Bicep IaC & OIDC CD
- [docs/module_22_ci_cd.md](docs/module_22_ci_cd.md) — GitHub Actions CI Pipeline
- [docs/module_21_security_reliability.md](docs/module_21_security_reliability.md) — Security, Prompt Defense, Retries & Circuit Breaker
- [docs/API_GUIDE.md](docs/API_GUIDE.md) & [docs/API_ARCHITECTURE.md](docs/API_ARCHITECTURE.md)
- [docs/OBSERVABILITY_GUIDE.md](docs/OBSERVABILITY_GUIDE.md) & [docs/OBSERVABILITY_ARCHITECTURE.md](docs/OBSERVABILITY_ARCHITECTURE.md)
- [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md)
