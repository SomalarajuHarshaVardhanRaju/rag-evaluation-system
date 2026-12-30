"""
Offline pytest suite for Module 18 API key authentication (`src/api_auth.py`).

No external API calls.
"""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from src.api import app, rate_limiter
from src.api_auth import (
    extract_api_key,
    get_configured_api_keys,
    verify_api_key_value,
)

client = TestClient(app)


def setup_function() -> None:
    rate_limiter.reset()


def test_extract_api_key_from_x_api_key() -> None:
    assert extract_api_key(x_api_key="  secret-123  ") == "secret-123"


def test_extract_api_key_from_bearer_header() -> None:
    assert extract_api_key(authorization="Bearer my-token-456") == "my-token-456"
    assert extract_api_key(authorization="bearer lower-token") == "lower-token"


def test_extract_api_key_returns_none_for_invalid_header() -> None:
    assert extract_api_key(authorization="Basic abc123") is None
    assert extract_api_key() is None


def test_configured_api_keys_deduplicate(monkeypatch) -> None:
    monkeypatch.setenv("RAG_API_KEY", "key-one")
    monkeypatch.setenv("RAG_API_KEYS", "key-two, key-one, key-three")
    assert get_configured_api_keys() == ["key-one", "key-two", "key-three"]


def test_verify_api_key_uses_constant_time_compare() -> None:
    with patch("src.api_auth.hmac.compare_digest", wraps=__import__("hmac").compare_digest) as spy:
        assert verify_api_key_value("valid-b", ["valid-a", "valid-b", "valid-c"]) is True
        # Must check every configured key without short-circuiting
        assert spy.call_count == 3

    assert verify_api_key_value("wrong", ["valid-a", "valid-b"]) is False
    assert verify_api_key_value("", ["valid-a"]) is False


def test_missing_api_key_returns_401(monkeypatch) -> None:
    monkeypatch.setenv("RAG_API_KEY", "test-secret-key")
    response = client.post("/api/v1/query", json={"question": "How many leave days?"})
    assert response.status_code == 401
    body = response.json()
    assert body["error"] == "http_error"
    assert "Missing API key" in body["detail"]
    assert body["request_id"]


def test_invalid_api_key_returns_401(monkeypatch) -> None:
    monkeypatch.setenv("RAG_API_KEY", "test-secret-key")
    response = client.post(
        "/api/v1/query",
        headers={"X-API-Key": "wrong-key"},
        json={"question": "How many leave days?"},
    )
    assert response.status_code == 401
    body = response.json()
    assert body["detail"] == "Invalid API key."


def test_server_unconfigured_auth_returns_503(monkeypatch) -> None:
    monkeypatch.delenv("RAG_API_KEY", raising=False)
    monkeypatch.delenv("RAG_API_KEYS", raising=False)
    response = client.post(
        "/api/v1/query",
        headers={"X-API-Key": "any-key"},
        json={"question": "How many leave days?"},
    )
    assert response.status_code == 503
    assert "not configured" in response.json()["detail"].lower()


def test_valid_api_key_x_header_and_bearer(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("RAG_API_KEY", "test-key-alpha")
    monkeypatch.setenv("RAG_API_KEYS", "test-key-beta")
    monkeypatch.setenv("FEEDBACK_LOG_PATH", str(tmp_path / "feedback.jsonl"))

    res_x = client.post(
        "/api/v1/feedback",
        headers={"X-API-Key": "test-key-alpha"},
        json={"request_id": "req-1", "rating": 5, "helpful": True},
    )
    assert res_x.status_code == 201

    res_bearer = client.post(
        "/api/v1/feedback",
        headers={"Authorization": "Bearer test-key-beta"},
        json={"request_id": "req-2", "rating": 4, "helpful": True},
    )
    assert res_bearer.status_code == 201
