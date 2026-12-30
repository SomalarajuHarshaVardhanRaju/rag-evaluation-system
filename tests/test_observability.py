"""
Offline pytest suite for Module 19: Observability, Tracing & Cost Analytics.

Zero external Gemini API calls — uses temporary SQLite DBs and mocked LLM/retriever.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from langchain_core.documents import Document

from src.api import app, rate_limiter
from src.cost_analytics import (
    TokenUsageRecord,
    calculate_cost,
    merge_token_records,
    record_token_usage,
)
from src.observability_config import get_observability_settings
from src.observability_db import ObservabilityDB
from src.tracing import RequestTraceCollector, redact_sensitive_text

TEST_API_KEY = "obs-unit-test-key"
client = TestClient(app, raise_server_exceptions=False)


def _mock_docs() -> list[Document]:
    return [
        Document(
            page_content="1. Annual Leave Policy\nFull-time employees receive 20 days of paid annual leave.",
            metadata={
                "source": "data/documents/sample_employee_handbook.pdf",
                "source_file": "sample_employee_handbook.pdf",
                "page": 0,
                "page_number": 1,
                "section": "1. Annual Leave Policy",
                "chunk_type": "policy",
                "rerank_score": 0.90,
                "rrf_score": 0.032787,
                "dense_score": 0.81,
                "bm25_score": 6.5,
            },
        )
    ]


def setup_function() -> None:
    rate_limiter.reset()


def test_trace_creation_and_request_correlation() -> None:
    collector = RequestTraceCollector(request_id="req-trace-001")
    with collector.span("api_request"):
        with collector.span("query_processing"):
            pass
        with collector.span("hybrid_retrieval"):
            pass
        with collector.span("llm_generation"):
            pass

    assert len(collector.spans) == 4
    root = [s for s in collector.spans if s["operation_name"] == "api_request"][0]
    children = [s for s in collector.spans if s["operation_name"] != "api_request"]

    assert root["parent_span_id"] is None
    assert all(s["request_id"] == "req-trace-001" for s in collector.spans)
    assert all(s["trace_id"] == collector.trace_id for s in collector.spans)
    assert all(s["parent_span_id"] == root["span_id"] for s in children)
    assert all(s["duration_ms"] >= 0 for s in collector.spans)
    assert all(s["status"] == "OK" for s in collector.spans)


def test_trace_error_redaction() -> None:
    collector = RequestTraceCollector(request_id="req-err-001")
    try:
        with collector.span("llm_generation"):
            raise RuntimeError("Upstream failed with Authorization Bearer secretToken123 and api_key=AIzaFakeKey1234567890")
    except RuntimeError:
        pass

    span = collector.spans[0]
    assert span["status"] == "ERROR"
    assert "secretToken123" not in (span["error_details"] or "")
    assert "AIzaFakeKey1234567890" not in (span["error_details"] or "")
    assert "[REDACTED]" in (span["error_details"] or "")
    assert "Bearer [REDACTED]" in redact_sensitive_text("Bearer abcDEF123")


def test_actual_vs_estimated_token_usage() -> None:
    actual_resp = SimpleNamespace(
        usage_metadata={"input_tokens": 120, "output_tokens": 30, "total_tokens": 150},
        response_metadata={},
    )
    actual_rec = record_token_usage(
        actual_resp, "hello world", "response text", model="gemini-test", provider="google"
    )
    assert actual_rec.token_source == "actual"
    assert actual_rec.input_tokens == 120
    assert actual_rec.output_tokens == 30
    assert actual_rec.total_tokens == 150

    no_usage_resp = SimpleNamespace(usage_metadata=None, response_metadata={})
    est_rec = record_token_usage(
        no_usage_resp,
        "How many annual paid leave days do employees receive?",
        "Employees receive 20 paid annual leave days.",
        model="gemini-test",
        provider="google",
    )
    assert est_rec.token_source == "estimated"
    assert est_rec.input_tokens > 0
    assert est_rec.output_tokens > 0
    assert est_rec.total_tokens == est_rec.input_tokens + est_rec.output_tokens

    merged = merge_token_records(actual_rec, est_rec)
    assert merged is not None
    assert merged.token_source == "estimated"
    assert merged.total_tokens == actual_rec.total_tokens + est_rec.total_tokens


def test_cost_calculation_configured_and_unconfigured(monkeypatch, tmp_path: Path) -> None:
    token_rec = TokenUsageRecord(
        model="gemini-custom-test",
        provider="google",
        input_tokens=500_000,
        output_tokens=200_000,
        total_tokens=700_000,
        token_source="actual",
    )

    # Unconfigured pricing -> pricing_configured=False, None costs (never fabricated)
    empty_pricing = tmp_path / "empty_pricing.json"
    empty_pricing.write_text(json.dumps({"models": {}}), encoding="utf-8")
    monkeypatch.setenv("PRICING_CONFIG_PATH", str(empty_pricing))
    monkeypatch.delenv("GEMINI_INPUT_PRICE_PER_1M_TOKENS", raising=False)
    monkeypatch.delenv("GEMINI_OUTPUT_PRICE_PER_1M_TOKENS", raising=False)

    unpriced = calculate_cost(token_rec, settings=get_observability_settings())
    assert unpriced.pricing_configured is False
    assert unpriced.total_cost_usd is None

    # Env override pricing -> exact deterministic calculation
    monkeypatch.setenv("GEMINI_INPUT_PRICE_PER_1M_TOKENS", "0.10")
    monkeypatch.setenv("GEMINI_OUTPUT_PRICE_PER_1M_TOKENS", "0.40")
    priced = calculate_cost(token_rec, settings=get_observability_settings())
    assert priced.pricing_configured is True
    assert priced.input_cost_usd == 0.05
    assert priced.output_cost_usd == 0.08
    assert priced.total_cost_usd == 0.13


def test_sqlite_persistence_percentiles_and_no_raw_prompts(tmp_path: Path) -> None:
    db_path = tmp_path / "obs.db"
    db = ObservabilityDB(db_path)

    for idx, latency in enumerate([100.0, 200.0, 300.0, 400.0, 500.0], start=1):
        req_id = f"req-{idx}"
        token_rec = TokenUsageRecord(
            model="gemini-3.5-flash-lite",
            provider="google",
            input_tokens=100,
            output_tokens=25,
            total_tokens=125,
            token_source="actual",
        )
        db.record_observation(
            request_id=req_id,
            trace_id=f"trace-{idx}",
            endpoint="/api/v1/query",
            method="POST",
            status_code=200 if idx < 5 else 500,
            total_latency_ms=latency,
            retrieval_latency_ms=40.0,
            reranking_latency_ms=5.0,
            context_latency_ms=2.0,
            llm_latency_ms=latency - 47.0,
            model="gemini-3.5-flash-lite",
            provider="google",
            question_length=32,
            top_k=3,
            source_count=1,
            token_record=token_rec,
            error_type="RuntimeError" if idx == 5 else None,
            spans=[
                {
                    "span_id": f"span-{idx}",
                    "trace_id": f"trace-{idx}",
                    "parent_span_id": None,
                    "request_id": req_id,
                    "operation_name": "api_request",
                    "start_time_utc": "2026-12-30T06:00:00+00:00",
                    "end_time_utc": "2026-12-30T06:00:01+00:00",
                    "duration_ms": latency,
                    "status": "OK" if idx < 5 else "ERROR",
                    "error_details": None,
                }
            ],
        )

    summary = db.get_summary_stats()
    assert summary["total_requests"] == 5
    assert summary["successful_requests"] == 4
    assert summary["failed_requests"] == 1
    assert summary["error_rate"] == 0.2
    assert summary["avg_latency_ms"] == 300.0
    assert summary["p50_latency_ms"] == 300.0
    assert summary["p95_latency_ms"] == 480.0
    assert summary["p99_latency_ms"] == 496.0
    assert summary["total_tokens"] == 625

    # Verify schema has no columns for raw prompt/answer/document/api_key
    with sqlite3.connect(str(db_path)) as conn:
        cols = {row[1].lower() for row in conn.execute("PRAGMA table_info(requests)").fetchall()}
        indexes = {row[1] for row in conn.execute("SELECT name, name FROM sqlite_master WHERE type='index'").fetchall()}
    for forbidden in ("prompt", "question", "answer", "api_key", "document_content"):
        assert forbidden not in cols
    assert "idx_requests_timestamp" in indexes
    assert "idx_spans_request_id" in indexes


def test_api_end_to_end_persists_trace_tokens_cost_and_metrics(monkeypatch, tmp_path: Path) -> None:
    obs_db_path = tmp_path / "api_obs.db"
    monkeypatch.setenv("RAG_API_KEY", TEST_API_KEY)
    monkeypatch.setenv("OBSERVABILITY_ENABLED", "true")
    monkeypatch.setenv("OBSERVABILITY_DB_PATH", str(obs_db_path))
    monkeypatch.setenv("PROMETHEUS_ENABLED", "true")
    monkeypatch.setenv("GEMINI_INPUT_PRICE_PER_1M_TOKENS", "0.10")
    monkeypatch.setenv("GEMINI_OUTPUT_PRICE_PER_1M_TOKENS", "0.40")
    monkeypatch.setenv("FEEDBACK_LOG_PATH", str(tmp_path / "feedback.jsonl"))

    mock_retriever = MagicMock()
    mock_retriever.invoke.return_value = _mock_docs()
    mock_llm = MagicMock()
    mock_llm.invoke.return_value = SimpleNamespace(
        content="Employees receive 20 paid annual leave days.",
        usage_metadata={"input_tokens": 200, "output_tokens": 50, "total_tokens": 250},
        response_metadata={},
    )

    secret_question = "CONFIDENTIAL_PROMPT_NEVER_LOG_ME annual leave?"
    with patch("src.api.get_retriever", return_value=mock_retriever), patch(
        "src.api.rag_pipeline.llm", mock_llm
    ):
        resp = client.post(
            "/api/v1/query",
            headers={"X-API-Key": TEST_API_KEY, "X-Request-ID": "req-e2e-obs-1"},
            json={"question": secret_question, "top_k": 3},
        )

    assert resp.status_code == 200
    assert "X-Trace-ID" in resp.headers

    db = ObservabilityDB(obs_db_path)
    spans = db.get_spans_for_request("req-e2e-obs-1")
    span_ops = {s["operation_name"] for s in spans}
    for expected_op in (
        "api_request",
        "authentication",
        "query_processing",
        "hybrid_retrieval",
        "reranking",
        "context_construction",
        "llm_generation",
        "response_formatting",
    ):
        assert expected_op in span_ops

    tokens = db.get_token_records("req-e2e-obs-1")
    assert len(tokens) == 1
    assert tokens[0]["total_tokens"] == 250
    assert tokens[0]["token_source"] == "actual"

    costs = db.get_cost_records("req-e2e-obs-1")
    assert len(costs) == 1
    assert costs[0]["pricing_configured"] == 1
    assert costs[0]["total_cost_usd"] == 0.00004

    # Ensure raw prompt text was NOT persisted in SQLite
    raw_bytes = obs_db_path.read_bytes()
    assert b"CONFIDENTIAL_PROMPT_NEVER_LOG_ME" not in raw_bytes
    assert TEST_API_KEY.encode("utf-8") not in raw_bytes

    # Check Prometheus /metrics endpoint exposes expected counters & no secrets/prompts
    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    metrics_text = metrics_resp.text
    assert "rag_requests_total" in metrics_text
    assert "rag_stage_latency_ms" in metrics_text
    assert "rag_tokens_total" in metrics_text
    assert "rag_estimated_cost_usd_total" in metrics_text
    assert "rag_requests_per_minute" in metrics_text
    assert TEST_API_KEY not in metrics_text
    assert "CONFIDENTIAL_PROMPT_NEVER_LOG_ME" not in metrics_text


def test_dashboard_smoke_with_observability_db(monkeypatch, tmp_path: Path) -> None:
    from streamlit.testing.v1 import AppTest

    obs_db_path = tmp_path / "dash_obs.db"
    db = ObservabilityDB(obs_db_path)
    db.record_observation(
        request_id="req-dash-1",
        trace_id="trace-dash-1",
        endpoint="/api/v1/query",
        method="POST",
        status_code=200,
        total_latency_ms=420.5,
        retrieval_latency_ms=85.0,
        reranking_latency_ms=4.5,
        context_latency_ms=1.2,
        llm_latency_ms=320.0,
        model="gemini-3.5-flash-lite",
        provider="google",
        question_length=40,
        top_k=3,
        source_count=1,
        token_record=TokenUsageRecord("gemini-3.5-flash-lite", "google", 150, 40, 190, "actual"),
        spans=[
            {
                "span_id": "span-dash-1",
                "trace_id": "trace-dash-1",
                "parent_span_id": None,
                "request_id": "req-dash-1",
                "operation_name": "api_request",
                "start_time_utc": "2026-12-30T06:00:00+00:00",
                "end_time_utc": "2026-12-30T06:00:00.42+00:00",
                "duration_ms": 420.5,
                "status": "OK",
                "error_details": None,
            }
        ],
    )

    monkeypatch.setenv("OBSERVABILITY_DB_PATH", str(obs_db_path))
    dashboard_path = Path(__file__).resolve().parent.parent / "src" / "dashboard.py"
    at = AppTest.from_file(str(dashboard_path), default_timeout=30).run()
    assert len(at.exception) == 0
    assert any("Observability" in h.value for h in at.header)


def test_app_observability_dashboard_missing_db(monkeypatch, tmp_path: Path) -> None:
    from streamlit.testing.v1 import AppTest

    missing_db = tmp_path / "missing_obs.db"
    monkeypatch.setenv("OBSERVABILITY_DB_PATH", str(missing_db))
    app_path = Path(__file__).resolve().parent.parent / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=30).run()

    assert len(at.exception) == 0
    assert any("Production Observability Dashboard" in h.value for h in at.header)
    assert any("Refresh Dashboard" in b.label for b in at.button)
    assert len(at.chat_input) > 0
    assert not missing_db.exists()


def test_app_observability_dashboard_populated_db(monkeypatch, tmp_path: Path) -> None:
    from streamlit.testing.v1 import AppTest

    obs_db_path = tmp_path / "app_obs.db"
    db = ObservabilityDB(obs_db_path)
    db.record_observation(
        request_id="req-app-1",
        trace_id="trace-app-1",
        endpoint="/api/v1/query",
        method="POST",
        status_code=200,
        total_latency_ms=350.0,
        retrieval_latency_ms=65.0,
        reranking_latency_ms=4.0,
        context_latency_ms=1.5,
        llm_latency_ms=279.5,
        model="gemini-3.5-flash-lite",
        provider="google",
        question_length=35,
        top_k=3,
        source_count=1,
        token_record=TokenUsageRecord("gemini-3.5-flash-lite", "google", 180, 45, 225, "actual"),
        spans=[
            {
                "span_id": "span-app-1",
                "trace_id": "trace-app-1",
                "parent_span_id": None,
                "request_id": "req-app-1",
                "operation_name": "api_request",
                "start_time_utc": "2026-12-30T06:30:00+00:00",
                "end_time_utc": "2026-12-30T06:30:00.35+00:00",
                "duration_ms": 350.0,
                "status": "OK",
                "error_details": None,
            }
        ],
    )

    monkeypatch.setenv("OBSERVABILITY_DB_PATH", str(obs_db_path))
    app_path = Path(__file__).resolve().parent.parent / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=30).run()

    assert len(at.exception) == 0
    assert any("Production Observability Dashboard" in h.value for h in at.header)
    metric_map = {m.label: m.value for m in at.metric}
    assert metric_map["Total RAG Requests"] == "1"
    assert metric_map["Input Tokens"] == "180"
    assert metric_map["Output Tokens"] == "45"
    assert metric_map["Estimated API Cost"] == "Pricing not configured."
    assert "P50 Latency" in metric_map
    assert "P95 Latency" in metric_map
    assert "P99 Latency" in metric_map
    assert len(at.chat_input) > 0
