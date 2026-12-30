# RAG Evaluation System — API Architecture

## Overview

The FastAPI service (`src/api.py`) exposes the existing optimized RAG pipeline as a secure, observable HTTP API while keeping a **single source of truth** across Streamlit chat (`app.py`), RAGAS evaluation (`src/evaluation.py`), and the Quality Dashboard (`src/dashboard.py`).

```mermaid
flowchart LR
    Client["API Client / UI"] --> MW["Middleware (Request ID + JSON Logging)"]
    MW --> Auth["API Key Auth (hmac.compare_digest)"]
    Auth --> RL["Sliding-Window Rate Limiter (HTTP 429)"]
    RL --> EP["Endpoints (/query, /chat, /feedback)"]
    EP --> Ret["src/retriever.py (HybridRerankRetriever)"]
    Ret --> Dense["ChromaDB Dense Search (employee_handbook)"]
    Ret --> BM25["Okapi BM25 Keyword Index"]
    Dense --> RRF["Reciprocal Rank Fusion (k=60)"]
    BM25 --> RRF
    RRF --> Rerank["Local Reranker (Coverage + Section + Bigrams)"]
    Rerank --> Gen["src/rag_pipeline.py (Google Gemini LLM)"]
    Gen --> Resp["RAGResponse (Answer, Sources, Latencies, Tokens)"]
```

## Request Lifecycle (`/api/v1/query` & `/api/v1/chat`)

```mermaid
sequenceDiagram
    participant C as Client
    participant A as FastAPI (src/api.py)
    participant R as Hybrid Retriever
    participant V as ChromaDB
    participant L as Gemini LLM

    C->>A: POST /api/v1/query (X-API-Key, question)
    A->>A: Assign/propagate X-Request-ID
    A->>A: Constant-time API key check
    A->>A: Sliding-window rate limit check
    A->>R: invoke(question, top_k)
    R->>V: Dense similarity search (top pool)
    R->>R: Okapi BM25 search + RRF + Local rerank
    R-->>A: Top-k unique ranked chunks + scores
    A->>L: Grounded prompt invocation
    L-->>A: Answer + usage_metadata (tokens)
    A-->>C: 200 RAGResponse (answer, sources, latencies, tokens)
```

## Key Design Decisions

1. **Zero Duplicate Vector Stores:** Reuses `COLLECTION_NAME = "employee_handbook"` and `CHROMA_PATH = data/chroma_db` directly from `src/vector_store.py`.
2. **Fail-Closed Constant-Time Auth:** `src/api_auth.py` reads `RAG_API_KEY` / `RAG_API_KEYS` solely from environment variables, validates every key via `hmac.compare_digest` without short-circuiting, and returns `401` on invalid/missing credentials (`503` if server auth is unconfigured).
3. **Observability Without Data Leaks:** `src/api_logging.py` emits single-line structured JSON logs with correlation `request_id`, HTTP status, split latencies (`retrieval_latency_ms`, `generation_latency_ms`, `total_latency_ms`), and token usage counters. Sensitive keys (`api_key`, `authorization`, `secret`, `password`, etc.) are automatically redacted, and raw user prompts/answers/comments are omitted from INFO logs.
4. **Configurable Rate Limiting:** Thread-safe sliding-window limiter keyed by a non-reversible SHA-256 hash of the client API key, returning `429 Too Many Requests` with `Retry-After`.
   - *Production scaling note:* Because the limiter is in-memory per process, multi-worker or multi-replica deployments should swap in a Redis-backed limiter (e.g., sliding window via sorted sets or Lua script).
5. **Separated Liveness & Readiness Probes:** `/health` stays lightweight for container restarts; `/ready` verifies both environment configuration and ChromaDB chunk availability.
6. **Container Hardening:** `Dockerfile` uses `python:3.10-slim`, runs as a non-root user (`appuser`), defines a `/health` `HEALTHCHECK`, and `.dockerignore` blocks `.env`, backups, caches, and logs from entering the image.
