"""
Module 39: Locust Load Test Scenarios (requires optional `pip install locust`).

Usage (against local non-production instance ONLY):
    locust -f tests/locustfile.py --host http://127.0.0.1:8000
"""

from __future__ import annotations

import os

try:
    from locust import HttpUser, between, task
except ImportError:
    HttpUser = object  # type: ignore[misc,assignment]
    between = lambda a, b: None  # type: ignore[assignment]
    task = lambda *a, **k: (lambda fn: fn)  # type: ignore[assignment]


class RAGAPIUser(HttpUser):  # type: ignore[misc,valid-type]
    wait_time = between(1, 3)

    def on_start(self) -> None:
        self.api_key = os.getenv("RAG_API_KEY", "")
        self.headers = {"X-API-Key": self.api_key} if self.api_key else {}

    @task(2)
    def check_health(self) -> None:
        self.client.get("/health")

    @task(5)
    def query_handbook(self) -> None:
        self.client.post(
            "/api/v1/query",
            headers=self.headers,
            json={"question": "How many annual paid leave days do employees receive?", "top_k": 3},
        )
