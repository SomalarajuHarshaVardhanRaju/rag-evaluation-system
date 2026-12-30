# Module 21: Production Security & Reliability Hardening

## Overview

Module 21 hardens the Conversational RAG Evaluation System against prompt injection, malformed inputs, transient Gemini outages, and cascading failures—without changing existing API contracts, retrieval quality, or observability flows.

## Architecture

```mermaid
flowchart LR
    Client["Client"] --> MW["Request ID + JSON Logs + OTel Trace"]
    MW --> Auth["API Key Auth (hmac.compare_digest)"]
    Auth --> RL["Sliding-Window Rate Limiter (HTTP 429)"]
    RL --> Val["Strict Pydantic Validation (HTTP 422)"]
    Val --> Ret["Hybrid Retrieval (BM25 + Dense + RRF + Rerank)"]
    Ret --> Sec["Prompt Injection Defense (src/prompt_security.py)"]
    Sec --> CB["Circuit Breaker: CLOSED / OPEN / HALF_OPEN"]
    CB --> Retry["Bounded Retry + Exp. Backoff + Timeout"]
    Retry --> LLM["Gemini LLM"]
```

## Components

### 1. API Security (`src/api_auth.py`)
- Validates `X-API-Key` or `Authorization: Bearer <token>` against `RAG_API_KEY` / `RAG_API_KEYS` using constant-time comparison (`hmac.compare_digest`) without short-circuiting.
- Protects `/api/v1/query`, `/api/v1/chat`, `/api/v1/feedback`, and `/api/v1/evaluation/latest`.
- Leaves `/health`, `/ready`, `/metrics`, and `/docs` accessible for probes and monitoring.
- Fail-closed: returns `401` on missing/invalid keys, `503` if server auth env vars are unset.
- Raw keys are never logged or returned; client rate-limit identities use a SHA-256 hash prefix.

### 2. Rate Limiting (`src/api.py`)
- Thread-safe `SlidingWindowRateLimiter` configured via `RATE_LIMIT_REQUESTS` (default `60`) and `RATE_LIMIT_WINDOW_SECONDS` (default `60`).
- Returns HTTP `429 Too Many Requests` with a `Retry-After` header when exceeded.
- *Multi-replica note:* In-memory per container; use Redis when horizontally scaling across multiple API replicas.

### 3. Strict Input Validation (`src/api_models.py`)
- `extra="forbid"` rejects unexpected payload keys (`HTTP 422`).
- Rejects null bytes (`\x00`) and whitespace-only strings.
- Enforces bounds: `question <= 2000 chars`, `ChatMessage.content <= 4000 chars`, `history <= 20 turns`, total history budget `<= 16000 chars`, `top_k` in `1..10`, `comment <= 1000 chars`.

### 4. Prompt Injection Protection (`src/prompt_security.py`)
- Wraps all retrieved documents inside explicit `<retrieved_documents>...</retrieved_documents>` boundaries.
- Escapes any embedded `<retrieved_documents>` / `</retrieved_documents>` tags inside untrusted text so malicious documents cannot escape the data boundary.
- Prepends highest-priority `DEFENSIVE_SYSTEM_RULES` instructing Gemini to treat retrieved text strictly as untrusted data and never reveal system prompts, secrets, or credentials.
- Logs heuristic signal names (e.g., `ignore_instructions`, `delimiter_escape`, `secret_exfiltration`) without logging raw document content.

### 5. Gemini Reliability (`src/llm_resilience.py`)
- **Retry with exponential backoff + jitter** for transient errors only (`429`, `500`, `502`, `503`, `504`, `RESOURCE_EXHAUSTED`, `UNAVAILABLE`, timeouts, disconnects).
- **Immediate fail-fast** on permanent errors (`400`, `401`, `403`, `404`, `API_KEY_INVALID`, `ValueError`) so bad credentials never trigger futile retries or open the circuit breaker.
- **Per-attempt timeout enforcement** bounded by `GEMINI_TIMEOUT_SECONDS`.

### 6. Circuit Breaker (`src/llm_resilience.py`)
State transitions:
- `CLOSED` → `OPEN`: after `GEMINI_CIRCUIT_FAILURE_THRESHOLD` consecutive transient failures.
- `OPEN` → `HALF_OPEN`: automatically after `GEMINI_CIRCUIT_RECOVERY_SECONDS`.
- `HALF_OPEN` → `CLOSED`: after `GEMINI_CIRCUIT_HALF_OPEN_SUCCESSES` consecutive successes.
- `HALF_OPEN` → `OPEN`: immediately on any transient failure during the probe.
- When `OPEN`, FastAPI returns **HTTP `503 Service Unavailable`** with `Retry-After` and safe `ErrorResponse` JSON without touching Gemini.

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN : transient failures >= threshold
    OPEN --> HALF_OPEN : recovery timeout elapsed
    HALF_OPEN --> CLOSED : probe succeeds
    HALF_OPEN --> OPEN : probe fails
```

### 7. Error Handling (`src/api.py`)
- Dedicated handlers for `HTTPException`, `RequestValidationError` (`422`), `CircuitBreakerOpenError` (`503`), and unhandled `Exception` (`500`).
- Every error includes `X-Request-ID` and returns a clean `ErrorResponse` JSON payload with no stack traces, API keys, or internal secret details.

## Configuration (`.env`)

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_TIMEOUT_SECONDS` | `30` | Timeout per Gemini call |
| `GEMINI_MAX_RETRIES` | `3` | Maximum retry attempts for transient errors |
| `GEMINI_RETRY_BASE_DELAY_SECONDS` | `1.0` | Initial exponential backoff delay |
| `GEMINI_RETRY_MAX_DELAY_SECONDS` | `10.0` | Cap on backoff delay |
| `GEMINI_CIRCUIT_FAILURE_THRESHOLD` | `5` | Consecutive transient failures before opening circuit |
| `GEMINI_CIRCUIT_RECOVERY_SECONDS` | `30` | Wait time before probing `HALF_OPEN` |
| `GEMINI_CIRCUIT_HALF_OPEN_SUCCESSES` | `1` | Probe successes required to close circuit |
| `RATE_LIMIT_REQUESTS` | `60` | Allowed requests per window per client key |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding window duration |

All variables are documented in `.env.example` and passed safely with non-secret defaults in `docker-compose.yml`. `.env` remains excluded by both `.gitignore` and `.dockerignore`.

## Testing Instructions

```powershell
cd C:\Users\Harsha\rag-evaluation-system
.\venv\Scripts\Activate.ps1

# Run full offline pytest suite (includes Module 21 security & reliability tests)
pytest -v

# Run only Module 21 tests
pytest -v tests/test_security_reliability.py

# Verify RAGAS regression gate
python -m src.regression_gate
```
