"""
Module 23 / Phase 2: Post-Deployment Smoke Test Script (Zero Extra Dependencies).

Verifies deployed Azure Container Apps endpoints:
- React frontend availability (`/`, `/healthz`)
- Optional Streamlit UI health (`/_stcore/health`)
- Backend probes via `--api-url` or proxied through `--frontend-url`:
  `/health`, `/ready`, `/docs`, `/metrics`
- API auth enforcement (`401` without API key)
- Authenticated checks when `RAG_API_KEY` env var is set:
  `GET /api/v1/evaluation/latest`, `GET /api/v2/documents`
- Optional live LLM checks (`--run-llm-checks`):
  `POST /api/v1/chat`, `POST /api/v2/agentic/query`

Never logs or prints API keys or secrets.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Optional


def _http_request(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[dict] = None,
    payload: Optional[dict] = None,
    timeout: float = 20.0,
) -> int:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = dict(headers or {})
    if body is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def _check_expect(
    label: str,
    url: str,
    expected_statuses: tuple[int, ...],
    *,
    method: str = "GET",
    headers: Optional[dict] = None,
    payload: Optional[dict] = None,
    timeout: float = 20.0,
) -> bool:
    try:
        code = _http_request(url, method=method, headers=headers, payload=payload, timeout=timeout)
        if code in expected_statuses:
            print(f"[PASS] {label}: {url} -> HTTP {code}")
            return True
        print(
            f"[FAIL] {label}: {url} -> HTTP {code} (expected {expected_statuses})",
            file=sys.stderr,
        )
        return False
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"[FAIL] {label}: {url} -> {exc}", file=sys.stderr)
        return False


def run_smoke_tests(
    *,
    frontend_url: Optional[str] = None,
    ui_url: Optional[str] = None,
    api_url: Optional[str] = None,
    run_llm_checks: bool = False,
    timeout: float = 20.0,
) -> int:
    if not frontend_url and not ui_url and not api_url:
        print("[FAIL] Provide at least one of --frontend-url, --ui-url, or --api-url.", file=sys.stderr)
        return 1

    ok = True

    if frontend_url:
        clean_fe = frontend_url.rstrip("/")
        ok &= _check_expect("Frontend root", f"{clean_fe}/", (200,), timeout=timeout)
        ok &= _check_expect("Frontend healthz", f"{clean_fe}/healthz", (200,), timeout=timeout)

    if ui_url:
        clean_ui = ui_url.rstrip("/")
        ok &= _check_expect("Streamlit UI health", f"{clean_ui}/_stcore/health", (200,), timeout=timeout)

    # Probe backend either directly via --api-url or through the React Nginx reverse proxy
    api_base = (api_url or frontend_url or "").rstrip("/")
    if api_base:
        ok &= _check_expect("API /health", f"{api_base}/health", (200,), timeout=timeout)
        ok &= _check_expect("API /ready", f"{api_base}/ready", (200,), timeout=timeout)
        ok &= _check_expect("API /docs", f"{api_base}/docs", (200,), timeout=timeout)
        ok &= _check_expect("API /metrics", f"{api_base}/metrics", (200,), timeout=timeout)
        ok &= _check_expect(
            "API auth enforcement (no key -> 401)",
            f"{api_base}/api/v1/evaluation/latest",
            (401,),
            timeout=timeout,
        )

        rag_api_key = os.getenv("RAG_API_KEY", "").strip()
        if rag_api_key:
            auth_headers = {"X-API-Key": rag_api_key}
            ok &= _check_expect(
                "Evaluation endpoint (auth)",
                f"{api_base}/api/v1/evaluation/latest",
                (200,),
                headers=auth_headers,
                timeout=timeout,
            )
            ok &= _check_expect(
                "Documents listing (auth)",
                f"{api_base}/api/v2/documents",
                (200,),
                headers=auth_headers,
                timeout=timeout,
            )
            if run_llm_checks:
                ok &= _check_expect(
                    "Chat endpoint (live LLM)",
                    f"{api_base}/api/v1/chat",
                    (200,),
                    method="POST",
                    headers=auth_headers,
                    payload={"question": "How many annual paid leave days are employees entitled to?", "history": [], "top_k": 2},
                    timeout=max(timeout, 45.0),
                )
                ok &= _check_expect(
                    "Agentic RAG endpoint (live LLM)",
                    f"{api_base}/api/v2/agentic/query",
                    (200,),
                    method="POST",
                    headers=auth_headers,
                    payload={"question": "How many sick leave days are available?", "top_k": 2, "max_iterations": 1},
                    timeout=max(timeout, 60.0),
                )
        else:
            print("[SKIP] Authenticated & LLM checks skipped (RAG_API_KEY env var not set).")

    return 0 if ok else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Post-deployment smoke tests for Azure Container Apps."
    )
    parser.add_argument(
        "--frontend-url",
        default=None,
        help="External HTTPS URL for rag-frontend (React + Nginx proxy).",
    )
    parser.add_argument(
        "--ui-url",
        default=None,
        help="Optional external HTTPS URL for rag-ui (Streamlit).",
    )
    parser.add_argument(
        "--api-url",
        default=None,
        help="Optional directly reachable base URL for rag-api.",
    )
    parser.add_argument(
        "--run-llm-checks",
        action="store_true",
        help="Also run live POST /api/v1/chat and /api/v2/agentic/query checks (consumes Gemini quota).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="Request timeout in seconds (default: 20).",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    raise SystemExit(
        run_smoke_tests(
            frontend_url=args.frontend_url,
            ui_url=args.ui_url,
            api_url=args.api_url,
            run_llm_checks=args.run_llm_checks,
            timeout=args.timeout,
        )
    )
