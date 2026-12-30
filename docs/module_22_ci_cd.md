# Module 22: CI/CD Automation with GitHub Actions

## Overview

`.github/workflows/ci.yml` implements a production-oriented Continuous Integration pipeline for the **Conversational RAG Evaluation System**. It runs automatically on pushes and pull requests to `main` and `development` without requiring live Gemini API credentials.

## Workflow Architecture

```mermaid
flowchart LR
    Trigger["push / pull_request (main, development)"] --> Test["test (Python 3.10, py_compile, pytest + JUnit XML)"]
    Trigger --> Sec["security-scan (pip-audit + JSON artifact)"]
    Test --> Gate["regression-gate (python -m src.regression_gate)"]
    Test --> Docker["docker-validation (compose config + build rag-api & rag-ui)"]
```

## Triggers & Workflow Guardrails

- **Events:** `push` and `pull_request` targeting `main` and `development`.
- **Permissions:** Least-privilege `contents: read` at workflow level (no write tokens or package-push permissions).
- **Concurrency:** Cancels superseded runs on the same branch/PR (`cancel-in-progress: true`).
- **Timeouts:** Explicit `timeout-minutes` on every job (`10`–`25` min) to prevent runaway billing.
- **Action versions:** Major-version pinned official actions (`actions/checkout@v4`, `actions/setup-python@v5`, `actions/upload-artifact@v4`, `docker/setup-buildx-action@v3`). *(For stricter supply-chain hardening, teams may pin full 40-character commit SHAs and automate updates via Dependabot.)*

## Jobs

### 1. `test` — Compile & Offline Pytest
1. Sets up Python `3.10` with pip caching keyed on `requirements.txt`.
2. Installs dependencies from `requirements.txt`.
3. Runs `python -m py_compile app.py src/*.py tests/*.py`.
4. Runs `pytest -v --junitxml=test-results/pytest-junit.xml` completely offline (all Gemini/retriever calls are mocked).
5. Uploads `pytest-junit-report` artifact with `if: always()` so reports are preserved even when tests fail.

### 2. `regression-gate` — RAGAS Quality Gate
- Runs after `test` succeeds (`needs: test`).
- Executes `python -m src.regression_gate --report reports/optimized_ragas_evaluation_report.json` (stdlib-only — fast, zero external API calls).
- Fails the pipeline if the report is missing or any metric falls below threshold (`Faithfulness >= 0.90`, `Context Precision >= 0.85`, `Context Recall >= 0.85`, `Answer Correctness >= 0.85`, `Overall Score >= 0.85`).

### 3. `security-scan` — Dependency Vulnerability Scanning
- Installs `requirements.txt` and `pip-audit`.
- Runs `pip-audit` producing both human-readable logs and `security-reports/pip-audit.json`.
- Fails the job when known vulnerabilities are detected (no silent suppressions).
- Uploads `pip-audit-report` artifact with `if: always()`.

### 4. `docker-validation` — Compose Validation & Image Builds
- Runs after `test` succeeds (`needs: test`).
- Copies `.env.example` to a temporary `.env` solely for `docker compose config -q`, then removes it in an `if: always()` cleanup step.
- Builds both `rag-api` (`Dockerfile`) and `rag-ui` (`Dockerfile.streamlit`) locally in the runner.
- Does **not** push images automatically to any container registry.

## Test Reports & Artifacts

Download artifacts from any GitHub Actions run page (**Summary → Artifacts**):
- **`pytest-junit-report`**: `test-results/pytest-junit.xml` (retained 14 days, uploaded even on failure).
- **`pip-audit-report`**: `security-reports/pip-audit.json` (retained 14 days, uploaded even on failure).

## Secrets Management

- **Never commit `.env`** (enforced by `.gitignore` and `.dockerignore`).
- Offline CI jobs (`test`, `regression-gate`, `security-scan`, `docker-validation`) require **zero** GitHub Secrets.
- If you later add an optional live-evaluation workflow against Gemini, configure repository secrets under **Settings → Secrets and variables → Actions**:
  - `GOOGLE_API_KEY`
  - `RAG_API_KEY`
  and never `echo` or print secret values in workflow logs.

## Debugging Failed Runs

1. **`test` failed:** Open the job log for the failing test name, and download `pytest-junit-report` for full tracebacks. Reproduce locally:
   ```powershell
   pytest -v --junitxml=test-results/pytest-junit.xml
   ```
2. **`regression-gate` failed:** Inspect which metric fell below threshold in the printed table. Re-run locally:
   ```powershell
   python -m src.regression_gate --report reports/optimized_ragas_evaluation_report.json
   ```
3. **`security-scan` failed:** Review the CVE IDs printed by `pip-audit` or download `pip-audit-report`. Upgrade the affected package in `requirements.txt` and re-run `pytest -v`. Any temporary exception must be documented with justification before ignoring.
4. **`docker-validation` failed:** Confirm Dockerfiles copy all required directories (`src/`, `config/`, `reports/`, `app.py`) and that `.dockerignore` does not exclude runtime files. Reproduce locally with Docker Desktop running:
   ```powershell
   docker compose config -q
   docker build -f Dockerfile -t rag-evaluation-api:ci .
   docker build -f Dockerfile.streamlit -t rag-evaluation-ui:ci .
   ```
