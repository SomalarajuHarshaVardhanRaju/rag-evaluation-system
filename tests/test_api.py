"""
Offline pytest suite for Module 18 FastAPI RAG service (`src/api.py`).

Uses FastAPI TestClient and mocks all Gemini LLM & retriever calls so zero
external API calls are made.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from langchain_core.documents import Document

from src.api import app, rate_limiter
from src.api_logging import JSONLogFormatter

TEST_API_KEY = "unit-test-rag-api-key"
client = TestClient(app, raise_server_exceptions=False)


def _mock_docs() -> list[Document]:
    return [
        Document(
            page_content="1. Annual Leave Policy\nFull-time employees receive 20 days of paid annual leave per calendar year.",
            metadata={
                "source": "data/documents/sample_employee_handbook.pdf",
                "source_file": "sample_employee_handbook.pdf",
                "page": 0,
                "page_number": 1,
                "section": "1. Annual Leave Policy",
                "chunk_type": "policy",
                "rerank_score": 0.91,
                "rrf_score": 0.032787,
                "dense_score": 0.81,
                "bm25_score": 6.92,
            },
        )
    ]


def _mock_llm_response(text: str, in_tok: int = 42, out_tok: int = 18) -> SimpleNamespace:
    return SimpleNamespace(
        content=text,
        usage_metadata={
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "total_tokens": in_tok + out_tok,
        },
        response_metadata={},
    )


def setup_function() -> None:
    rate_limiter.reset()


def test_health_endpoint() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "rag-evaluation-api"
    assert "timestamp_utc" in body
    assert "X-Request-ID" in response.headers


def test_ready_endpoint_when_ready(monkeypatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-google-key")
    monkeypatch.setenv("RAG_API_KEY", TEST_API_KEY)

    fake_stats = {
        "collection_name": "employee_handbook",
        "total_chunks": 10,
        "unique_chunks": 10,
        "duplicate_chunks": 0,
        "sources": ["sample_employee_handbook.pdf"],
    }
    with patch("src.api.get_collection_stats", return_value=fake_stats):
        response = client.get("/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["total_chunks"] == 10
    assert body["unique_chunks"] == 10
    assert body["google_api_key_configured"] is True
    assert body["rag_api_auth_configured"] is True


def test_ready_endpoint_returns_503_when_missing_keys(monkeypatch) -> None:
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("RAG_API_KEY", raising=False)
    monkeypatch.delenv("RAG_API_KEYS", raising=False)

    fake_stats = {
        "collection_name": "employee_handbook",
        "total_chunks": 10,
        "unique_chunks": 10,
        "duplicate_chunks": 0,
        "sources": ["sample_employee_handbook.pdf"],
    }
    with patch("src.api.get_collection_stats", return_value=fake_stats):
        response = client.get("/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["google_api_key_configured"] is False
    assert body["rag_api_auth_configured"] is False


def test_query_endpoint_response_schema(monkeypatch) -> None:
    monkeypatch.setenv("RAG_API_KEY", TEST_API_KEY)

    mock_retriever = MagicMock()
    mock_retriever.invoke.return_value = _mock_docs()
    mock_llm = MagicMock()
    mock_llm.invoke.return_value = _mock_llm_response(
        "Full-time employees receive 20 days of paid annual leave per calendar year."
    )

    with patch("src.api.get_retriever", return_value=mock_retriever), patch(
        "src.api.rag_pipeline.llm", mock_llm
    ):
        response = client.post(
            "/api/v1/query",
            headers={"X-API-Key": TEST_API_KEY, "X-Request-ID": "req-test-123"},
            json={
                "question": "How many annual paid leave days do employees receive?",
                "top_k": 3,
            },
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req-test-123"
    body = response.json()
    assert body["request_id"] == "req-test-123"
    assert "20 days" in body["answer"]
    assert len(body["sources"]) == 1
    src = body["sources"][0]
    assert src["document"] == "sample_employee_handbook.pdf"
    assert src["page"] == 1
    assert src["section"] == "1. Annual Leave Policy"
    assert src["rerank_score"] == 0.91
    assert body["retrieval_latency_ms"] >= 0
    assert body["generation_latency_ms"] >= 0
    assert body["total_latency_ms"] >= 0
    assert body["token_usage"] == {
        "input_tokens": 42,
        "output_tokens": 18,
        "total_tokens": 60,
    }


def test_chat_endpoint_with_history(monkeypatch) -> None:
    monkeypatch.setenv("RAG_API_KEY", TEST_API_KEY)

    mock_retriever = MagicMock()
    mock_retriever.invoke.return_value = _mock_docs()
    mock_llm = MagicMock()
    mock_llm.invoke.side_effect = [
        _mock_llm_response("How many annual paid leave days can be carried forward?", 20, 10),
        _mock_llm_response("Up to 5 unused days can be carried forward.", 50, 12),
    ]

    with patch("src.api.get_retriever", return_value=mock_retriever), patch(
        "src.api.rag_pipeline.llm", mock_llm
    ):
        response = client.post(
            "/api/v1/chat",
            headers={"X-API-Key": TEST_API_KEY},
            json={
                "question": "How many can be carried forward?",
                "session_id": "sess-001",
                "history": [
                    {"role": "user", "content": "Tell me about annual leave."},
                    {"role": "assistant", "content": "Employees get 20 paid days."},
                ],
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "sess-001"
    assert body["standalone_question"] == "How many annual paid leave days can be carried forward?"
    assert "5 unused days" in body["answer"]
    assert body["token_usage"]["total_tokens"] == 92


def test_invalid_request_body_returns_422(monkeypatch) -> None:
    monkeypatch.setenv("RAG_API_KEY", TEST_API_KEY)

    response = client.post(
        "/api/v1/query",
        headers={"X-API-Key": TEST_API_KEY},
        json={"question": "   ", "top_k": 99},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "validation_error"
    assert body["request_id"]


def test_rate_limiting_returns_429(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("RAG_API_KEY", TEST_API_KEY)
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "2")
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", "60")
    monkeypatch.setenv("FEEDBACK_LOG_PATH", str(tmp_path / "feedback.jsonl"))

    payload = {"request_id": "req-rl", "rating": 5, "helpful": True}
    headers = {"X-API-Key": TEST_API_KEY}

    assert client.post("/api/v1/feedback", headers=headers, json=payload).status_code == 201
    assert client.post("/api/v1/feedback", headers=headers, json=payload).status_code == 201

    limited = client.post("/api/v1/feedback", headers=headers, json=payload)
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers
    assert "rate limit exceeded" in limited.json()["detail"].lower()


def test_internal_error_handled_without_leaking_secrets(monkeypatch) -> None:
    monkeypatch.setenv("RAG_API_KEY", TEST_API_KEY)

    mock_retriever = MagicMock()
    mock_retriever.invoke.side_effect = RuntimeError("internal boom secret-token")

    with patch("src.api.get_retriever", return_value=mock_retriever):
        response = client.post(
            "/api/v1/query",
            headers={"X-API-Key": TEST_API_KEY},
            json={"question": "How many leave days?"},
        )

    assert response.status_code == 500
    body = response.json()
    assert body["error"] == "internal_server_error"
    assert "secret-token" not in body["detail"]
    assert body["request_id"]


def test_json_log_formatter_redacts_sensitive_fields() -> None:
    formatter = JSONLogFormatter()
    record = logging.LogRecord(
        name="rag_api",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="test_event",
        args=(),
        exc_info=None,
    )
    record.fields = {
        "api_key": "super-secret-value",
        "authorization": "Bearer xyz",
        "token_usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
    }
    parsed = json.loads(formatter.format(record))
    assert parsed["api_key"] == "[REDACTED]"
    assert parsed["authorization"] == "[REDACTED]"
    assert parsed["token_usage"] == {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
