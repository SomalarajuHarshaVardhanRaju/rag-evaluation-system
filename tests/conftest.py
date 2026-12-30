"""
Shared pytest configuration ensuring unit tests never pollute the live
`data/observability.db` telemetry database.
"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_observability_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("OBSERVABILITY_DB_PATH", str(tmp_path / "test_observability.db"))
