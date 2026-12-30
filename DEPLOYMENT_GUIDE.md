# Production Deployment, Docker & CI/CD Guide (Module 20)

This guide explains how to containerize, run, test, and operate the **Conversational RAG Evaluation System** using Docker, Docker Compose, and GitHub Actions.

---

## 1. Architecture Overview

| Service | Container | Port | Health Check | Role |
|---|---|---|---|---|
| `rag-api` | `Dockerfile` | `8000` | `GET /health` | FastAPI backend (Hybrid BM25 + Dense + RRF + Reranker, Gemini LLM, OpenTelemetry, Prometheus, SQLite writer) |
| `rag-ui` | `Dockerfile.streamlit` | `8501` | `GET /_stcore/health` | Streamlit chat + Production Observability Dashboard (`app.py`), communicating with `http://rag-api:8000` over `rag-network` |

Both containers share persistent bind-mounted directories:
- `./data/chroma_db` → `/app/data/chroma_db` (persistent ChromaDB `employee_handbook` collection)
- `./data/observability` → `/app/data/observability` (persistent SQLite `observability.db` + WAL/SHM sibling files)
- `./reports` → `/app/reports` (RAGAS reports and API feedback JSONL)

---

## 2. Prerequisites

- Docker Desktop (Windows / macOS) or Docker Engine + Docker Compose v2 (Linux)
- Python 3.10+ (for local development and offline tests)
- A Google Gemini API key (`GOOGLE_API_KEY`)

Verify Docker installation:

```powershell
docker --version
docker compose version
```

---

## 3. Environment Setup & API Authentication

1. Copy `.env.example` to `.env` if you do not already have one:

```powershell
Copy-Item .env.example .env
```

2. Generate a secure random `RAG_API_KEY`:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

3. Update `.env` (never commit `.env` — it is ignored by both `.gitignore` and `.dockerignore`):

```dotenv
GOOGLE_API_KEY="your-real-gemini-api-key"
GEMINI_MODEL="gemini-3.5-flash-lite"
GEMINI_EMBEDDING_MODEL="gemini-embedding-001"
RAG_API_KEY="your-generated-random-secret"
OBSERVABILITY_ENABLED="true"
OTEL_ENABLED="true"
PROMETHEUS_ENABLED="true"
```

---

## 4. Docker Compose Deployment (Recommended)

Start both FastAPI (`rag-api`) and Streamlit (`rag-ui`):

```powershell
cd C:\Users\Harsha\rag-evaluation-system

# Validate Compose configuration
docker compose config -q

# Build images and start in detached mode
docker compose up --build -d

# Check container health status
docker compose ps

# Follow logs
docker compose logs -f rag-api
docker compose logs -f rag-ui
```

Access URLs:
- Streamlit UI & Observability Dashboard: `http://localhost:8501`
- FastAPI Swagger Docs: `http://localhost:8000/docs`
- FastAPI Liveness Probe: `http://localhost:8000/health`
- FastAPI Readiness Probe: `http://localhost:8000/ready`
- Prometheus Metrics: `http://localhost:8000/metrics`

Stop cleanly (persistent volumes remain on disk):

```powershell
docker compose down
```

### Internal Service Communication

Inside Docker Compose, `rag-ui` receives:

```text
RAG_API_BASE_URL=http://rag-api:8000
```

It calls `rag-api` using the Docker DNS service name (`rag-api`), **never** `localhost`. When running `streamlit run app.py` directly on your host machine with `RAG_API_BASE_URL` unset, it automatically falls back to direct local pipeline mode.

---

## 5. Standalone Docker Builds

```powershell
# Build backend image (.env and secrets are excluded via .dockerignore)
docker build -f Dockerfile -t rag-evaluation-api:latest .

# Build frontend image
docker build -f Dockerfile.streamlit -t rag-evaluation-ui:latest .

# Run backend standalone
docker run --rm -p 8000:8000 --env-file .env `
  -v "${PWD}\data\chroma_db:/app/data/chroma_db" `
  -v "${PWD}\data\observability:/app/data/observability" `
  -v "${PWD}\reports:/app/reports" `
  rag-evaluation-api:latest
```

---

## 6. Persistent Volumes

Why `./data/observability` is mounted as a **directory** instead of a single `.db` file:
- SQLite runs in **WAL mode**, creating `observability.db-wal` and `observability.db-shm` alongside `observability.db`.
- Mounting the directory ensures both containers see consistent database state and avoids Docker Desktop creating a directory where a file was expected.

---

## 7. Testing & CI/CD Pipeline

Local verification:

```powershell
.\venv\Scripts\Activate.ps1
python -m py_compile app.py src/*.py tests/*.py
pytest -v
python -m src.regression_gate
```

GitHub Actions (`.github/workflows/ci.yml`) runs three jobs on every push / PR to `main` or `master`:
1. **`compile-and-test`**: Sets up Python `3.10`, installs `requirements.txt`, compiles all Python files, and runs the offline `pytest` suite (zero external Gemini API calls).
2. **`regression-gate`**: Evaluates the saved `reports/optimized_ragas_evaluation_report.json` against the quality thresholds without requiring live Gemini credentials.
3. **`docker-compose-validate`**: Validates `docker-compose.yml` syntax using a temporary placeholder `.env` copied from `.env.example`.

---

## 8. Troubleshooting

- **`docker compose` command not found:** Ensure Docker Desktop is running and Compose v2 is enabled.
- **`GET /ready` returns `503`:** Check `details` in the response JSON — either `GOOGLE_API_KEY` / `RAG_API_KEY` is missing in `.env`, or `data/chroma_db` has no indexed chunks (`python -m src.vector_store`).
- **UI shows `API: Offline` in Docker:** Confirm `docker compose ps` shows `rag-api` as `healthy` and verify `RAG_API_BASE_URL=http://rag-api:8000` is set on `rag-ui`.
- **SQLite permission error inside container:** Both images run as non-root `appuser`. On Linux hosts, ensure mounted host directories (`data/chroma_db`, `data/observability`, `reports`) are writable by the container user.
- **No cost values in Observability Dashboard:** Populate `config/pricing.json` or set `GEMINI_INPUT_PRICE_PER_1M_TOKENS` / `GEMINI_OUTPUT_PRICE_PER_1M_TOKENS` in `.env`.

---

## 9. Production Deployment Considerations

- **Secrets management:** Replace `.env` files with a cloud secrets manager (AWS Secrets Manager, GCP Secret Manager, Azure Key Vault, or Kubernetes Secrets).
- **HTTPS / Reverse proxy:** Terminate TLS in front of `rag-api` and `rag-ui` using Nginx, Caddy, Traefik, or a cloud load balancer.
- **Distributed state:** For multi-replica scaling, replace the in-memory sliding-window rate limiter with Redis and migrate SQLite telemetry to PostgreSQL + managed Prometheus/Grafana/Tempo.
- **Vector store scaling:** Move persistent ChromaDB to a managed vector service (Chroma server, Qdrant, Weaviate, or pgvector) when scaling past a single node.
- **Image pinning:** Pin exact package versions in `requirements.txt` (via `pip freeze` or `uv lock`) before promoting images to production registries.
