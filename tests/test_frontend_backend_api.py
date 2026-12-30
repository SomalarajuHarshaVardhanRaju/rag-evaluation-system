"""Offline tests for the added `/api/v2/*` endpoints powering the React UI."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api import app

TEST_KEY = "ui-backend-test-key"
client = TestClient(app)


def test_ui_support_endpoints(monkeypatch) -> None:
    monkeypatch.setenv("RAG_API_KEY", TEST_KEY)
    headers = {"X-API-Key": TEST_KEY}

    obs = client.get("/api/v2/observability/summary", headers=headers)
    assert obs.status_code == 200
    assert "summary" in obs.json()

    eval_hist = client.get("/api/v2/evaluation/history", headers=headers)
    assert eval_hist.status_code == 200
    assert "optimized" in eval_hist.json()

    sec = client.get("/api/v2/security/overview", headers=headers)
    assert sec.status_code == 200
    assert "rbac_roles" in sec.json()

    settings = client.get("/api/v2/settings", headers=headers)
    assert settings.status_code == 200
    # Ensure no API key secret ever leaks
    assert "GOOGLE_API_KEY" not in settings.text
    assert TEST_KEY not in settings.text
