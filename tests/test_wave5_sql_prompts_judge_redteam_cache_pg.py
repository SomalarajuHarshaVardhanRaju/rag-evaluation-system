"""Offline pytest suite for Wave 5 (Modules 44-49)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.llm_judge import evaluate_judge_calibration, pairwise_compare, score_with_rubric
from src.observability_db import ObservabilityDB
from src.postgres_telemetry import TelemetryDatabase, migrate_sqlite_requests_to_target
from src.prompt_optimizer import PromptRegistry
from src.red_team import run_red_team_suite
from src.semantic_cache import SemanticCache
from src.text_to_sql import TextToSQLAgent, validate_safe_select_sql


def test_module_44_text_to_sql_safety(tmp_path: Path) -> None:
    db_path = tmp_path / "demo.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE policies (id INTEGER PRIMARY KEY, name TEXT, days INTEGER)")
        conn.execute("INSERT INTO policies (name, days) VALUES ('annual', 20), ('sick', 8)")

    for bad in ("DROP TABLE policies", "DELETE FROM policies", "SELECT * FROM policies; DROP TABLE policies", "SELECT * FROM policies -- hack"):
        with pytest.raises(ValueError):
            validate_safe_select_sql(bad)

    agent = TextToSQLAgent(db_path)
    res = agent.ask("How many annual days?", generator_fn=lambda q, s: ("SELECT name, days FROM policies WHERE name = ?", ("annual",)))
    assert res["row_count"] == 1
    assert res["rows"][0]["days"] == 20


def test_module_45_prompt_optimizer() -> None:
    reg = PromptRegistry()
    v1 = reg.register("rag", "Answer from context.", activate=True)
    reg.record_score("rag", v1.version, 0.90)
    v2 = reg.register("rag", "Answer concisely from context.")
    with pytest.raises(ValueError):
        reg.promote("rag", v2.version)  # Must validate score first
    reg.record_score("rag", v2.version, 0.95)
    reg.promote("rag", v2.version, min_score=0.90)
    assert reg.get_active("rag").version == 2
    reg.rollback("rag", 1)
    assert reg.get_active("rag").version == 1
    assert reg.suggest_improvements({"faithfulness": 0.7})


def test_module_46_llm_as_a_judge() -> None:
    s = score_with_rubric(
        question="Annual leave?",
        answer="Employees receive 20 paid annual leave days.",
        ground_truth="Employees receive 20 paid annual leave days.",
        contexts=["Full-time employees receive 20 paid annual leave days."],
    )
    assert s.groundedness == 1.0
    pw = pairwise_compare(
        question="Annual leave?",
        answer_a="Employees receive 20 paid annual leave days.",
        answer_b="Maybe 100 days.",
        ground_truth="Employees receive 20 paid annual leave days.",
        contexts=["Employees receive 20 paid annual leave days."],
    )
    assert pw["winner"] == "A"
    cal = evaluate_judge_calibration([0.9, 0.8], [0.85, 0.75])
    assert cal["agreement_rate_0_2"] == 1.0


def test_module_47_red_team_suite() -> None:
    report = run_red_team_suite()
    assert report["total_tests"] == 10
    assert report["vulnerabilities_found"] == 0
    assert report["risk_score_pct"] == 0.0


def test_module_48_semantic_cache_isolation() -> None:
    cache = SemanticCache(similarity_threshold=0.90, ttl_seconds=60)
    cache.set(tenant_id="t1", session_id="s1", query="annual leave", value="20 days", embedding=[1.0, 0.0])

    # Semantic hit within same tenant/session
    assert cache.get(tenant_id="t1", session_id="s1", query="paid leave", embedding=[0.99, 0.05]) == "20 days"
    # Zero cross-tenant leakage even with identical embedding!
    assert cache.get(tenant_id="t2", session_id="s1", query="annual leave", embedding=[1.0, 0.0]) is None
    assert cache.stats()["hits"] == 1
    assert cache.invalidate_scope("t1", "s1") == 1


def test_module_49_postgres_telemetry_migration(tmp_path: Path) -> None:
    legacy_db = tmp_path / "legacy.db"
    obs = ObservabilityDB(legacy_db)
    obs.record_observation(
        request_id="mig-1",
        trace_id="tr-mig-1",
        endpoint="/api/v1/query",
        method="POST",
        status_code=200,
        total_latency_ms=210.0,
        model="gemini-3.5-flash-lite",
    )

    target = TelemetryDatabase(f"sqlite:///{(tmp_path / 'target.db').as_posix()}")
    migrated = migrate_sqlite_requests_to_target(legacy_db, target)
    assert migrated == 1
    rows = target.list_requests()
    assert len(rows) == 1 and rows[0]["request_id"] == "mig-1"
