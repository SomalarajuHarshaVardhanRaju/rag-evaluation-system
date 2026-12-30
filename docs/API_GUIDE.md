# RAG Evaluation System — API Guide

Production-oriented FastAPI service wrapping the existing optimized hybrid RAG pipeline (ChromaDB dense search + Okapi BM25 + Reciprocal Rank Fusion + local reranking + Google Gemini).

## 1. Environment Configuration (`.env`)

Configure these variables in your local `.env` file (never commit `.env` or hardcode secrets):

```dotenv
# Existing Gemini configuration
GOOGLE_API_KEY="your-gemini-api-key"
GEMINI_MODEL="gemini-3.5-flash-lite"
GEMINI_EMBEDDING_MODEL="gemini-embedding-001"

# Module 18 API authentication (generate a strong random secret)
RAG_API_KEY="replace-with-a-strong-random-api-key"
# Optional: comma-separated keys to support zero-downtime key rotation
# RAG_API_KEYS="key-v1,key-v2"

# Rate limiting (per API key / client identity)
RATE_LIMIT_REQUESTS="60"
RATE_LIMIT_WINDOW_SECONDS="60"

# Logging & optional feedback path
LOG_LEVEL="INFO"
# FEEDBACK_LOG_PATH="reports/api_feedback.jsonl"
```

Generate a strong API key in PowerShell:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

## 2. Local Setup & Run

```powershell
cd C:\Users\Harsha\rag-evaluation-system
.\venv\Scripts\Activate.ps1

# Start the API server
uvicorn src.api:app --host 0.0.0.0 --port 8000 --reload
```

Interactive OpenAPI docs:
- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

## 3. Authentication

All `/api/v1/*` endpoints require an API key validated with constant-time comparison (`hmac.compare_digest`). Supply either header:

- `X-API-Key: <your-rag-api-key>`
- `Authorization: Bearer <your-rag-api-key>`

`/health` and `/ready` are public for liveness/readiness probes.

## 4. Endpoints

### `GET /health` (Public)
Liveness probe confirming the FastAPI process is running.

**Response (`200 OK`):**
```json
{
  "status": "ok",
  "service": "rag-evaluation-api",
  "version": "1.0.0",
  "timestamp_utc": "2026-12-30T06:00:00+00:00"
}
```

### `GET /ready` (Public)
Readiness probe checking `GOOGLE_API_KEY`, `RAG_API_KEY`/`RAG_API_KEYS`, and the shared ChromaDB collection (`employee_handbook`).

**Response (`200 OK`):**
```json
{
  "status": "ready",
  "collection_name": "employee_handbook",
  "chroma_path": "C:\\Users\\Harsha\\rag-evaluation-system\\data\\chroma_db",
  "total_chunks": 10,
  "unique_chunks": 10,
  "duplicate_chunks": 0,
  "google_api_key_configured": true,
  "rag_api_auth_configured": true,
  "details": null
}
```

Returns `503 Service Unavailable` if any required variable or the vector store is missing/empty.

### `POST /api/v1/query` (Auth + Rate Limit)
Single-turn RAG question answering.

**Request:**
```json
{
  "question": "How many annual paid leave days do employees receive?",
  "top_k": 3,
  "use_hybrid": true,
  "use_reranker": true
}
```

**Response (`200 OK`):**
```json
{
  "request_id": "d2f1a8c4-...",
  "answer": "Full-time employees receive 20 days of paid annual leave per calendar year.",
  "sources": [
    {
      "document": "sample_employee_handbook.pdf",
      "page": 1,
      "section": "1. Annual Leave Policy",
      "chunk_type": "policy",
      "snippet": "1. Annual Leave Policy\nFull-time employees receive 20 days...",
      "rerank_score": 0.675,
      "rrf_score": 0.032787,
      "dense_score": 0.8078,
      "bm25_score": 6.929
    }
  ],
  "source_citations": [
    "sample_employee_handbook.pdf, Page 1 (1. Annual Leave Policy)"
  ],
  "standalone_question": null,
  "session_id": null,
  "retrieval_latency_ms": 245.12,
  "generation_latency_ms": 612.84,
  "total_latency_ms": 858.31,
  "token_usage": {
    "input_tokens": 182,
    "output_tokens": 19,
    "total_tokens": 201
  }
}
```

### `POST /api/v1/chat` (Auth + Rate Limit)
Multi-turn conversational RAG with standalone query contextualization.

**Request:**
```json
{
  "question": "How many unused days can be carried forward?",
  "session_id": "sess-123",
  "history": [
    {"role": "user", "content": "How many annual paid leave days do employees receive?"},
    {"role": "assistant", "content": "Full-time employees receive 20 days of paid annual leave."}
  ],
  "top_k": 3,
  "use_hybrid": true,
  "use_reranker": true
}
```

Returns the same `RAGResponse` schema with `standalone_question` and `session_id` populated.

### `POST /api/v1/feedback` (Auth + Rate Limit)
Records user rating and optional comment to `reports/api_feedback.jsonl` (never logs raw comment text to stdout logs).

**Request:**
```json
{
  "request_id": "d2f1a8c4-...",
  "rating": 5,
  "helpful": true,
  "comment": "Exact answer with accurate citation."
}
```

**Response (`201 Created`):**
```json
{
  "status": "recorded",
  "feedback_id": "9a1c3f20-...",
  "request_id": "d2f1a8c4-...",
  "timestamp_utc": "2026-12-30T06:01:00+00:00"
}
```

## 5. Error Codes

| HTTP Status | Meaning |
|---|---|
| `401 Unauthorized` | Missing or invalid API key |
| `422 Unprocessable Entity` | Request payload failed Pydantic validation |
| `429 Too Many Requests` | Rate limit exceeded (`Retry-After` header included) |
| `500 Internal Server Error` | Unhandled server error (safe generic message + `request_id`) |
| `503 Service Unavailable` | Server auth not configured or `/ready` check failed |

Every response (including errors) includes an `X-Request-ID` header for log correlation.

## 6. Docker Deployment

```powershell
# Build image (.env and secrets are excluded via .dockerignore)
docker build -t rag-evaluation-api:1.0.0 .

# Run container passing secrets at runtime
docker run --rm -p 8000:8000 --env-file .env `
  -v "${PWD}\data\chroma_db:/app/data/chroma_db" `
  rag-evaluation-api:1.0.0
```
