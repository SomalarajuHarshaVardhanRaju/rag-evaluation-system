"""
Offline pytest suite for Module 25: Production Readiness, SLOs & Disaster Recovery.

Covers:
- SLO compliance, breach detection, error budgets, and NO_DATA handling
- Release readiness checker pass/fail scenarios
- Backup creation, SHA-256 manifest verification, tamper detection, and .env exclusion
- Restore confirmation guard, path traversal protection, and SQLite consistency
- Rollback helper dry-run, identifier validation, confirmation guard, and health check
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.rollback_azure import build_rollback_commands, execute_rollback
from src.backup_restore import create_backup, restore_backup, verify_backup
from src.cost_analytics import TokenUsageRecord
from src.observability_db import ObservabilityDB
from src.release_readiness import (
    check_junit_tests,
    check_regression_gate,
    check_security_scan,
    check_slo_compliance,
    run_release_readiness,
)
from src.slo_engine import evaluate_slos


# --------------------------------------------------
# SLO ENGINE TESTS
# --------------------------------------------------

def test_slo_returns_no_data_when_db_missing(tmp_path: Path) -> None:
    report = evaluate_slos(db_path=tmp_path / "missing.db")
    assert report["overall_status"] == "NO_DATA"
    assert len(report["unavailable"]) == 5
    for item in report["slos"]:
        assert item["status"] == "NO_DATA"
        assert item["actual"] is None


def test_slo_compliant_and_breach_calculations(tmp_path: Path) -> None:
    db_path = tmp_path / "slo_obs.db"
    db = ObservabilityDB(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()

    # Record 10 requests: 9 OK (200), 1 5xx (500) -> 90% availability (breaches 99.5%!)
    for idx in range(1, 11):
        is_err = idx == 10
        db.record_observation(
            request_id=f"slo-req-{idx}",
            trace_id=f"slo-trace-{idx}",
            endpoint="/api/v1/query",
            method="POST",
            status_code=500 if is_err else 200,
            total_latency_ms=4000.0 if is_err else 500.0,
            token_record=TokenUsageRecord("gemini-3.5-flash-lite", "google", 10, 5, 15, "actual"),
            timestamp_utc=now_iso,
            spans=[
                {
                    "span_id": f"slo-span-{idx}",
                    "trace_id": f"slo-trace-{idx}",
                    "parent_span_id": None,
                    "request_id": f"slo-req-{idx}",
                    "operation_name": "llm_generation",
                    "start_time_utc": now_iso,
                    "end_time_utc": now_iso,
                    "duration_ms": 200.0,
                    "status": "ERROR" if is_err else "OK",
                    "error_details": "simulated 500" if is_err else None,
                }
            ],
        )

    report = evaluate_slos(db_path=db_path)
    assert report["overall_status"] == "BREACH"
    assert "api_availability" in report["breaches"]
    assert "http_5xx_error_rate" in report["breaches"]
    assert "rag_response_success_rate" in report["breaches"]
    assert "gemini_dependency_success_rate" in report["breaches"]

    by_name = {s["name"]: s for s in report["slos"]}
    assert by_name["api_availability"]["actual"] == 0.9
    assert by_name["api_availability"]["error_budget_remaining_pct"] == 0.0
    assert by_name["http_5xx_error_rate"]["actual"] == 0.1
    assert by_name["p95_request_latency_ms"]["status"] == "PASS"  # P95 interpolated <= 3000ms


# --------------------------------------------------
# RELEASE READINESS TESTS
# --------------------------------------------------

def test_release_readiness_detects_failures(tmp_path: Path, monkeypatch) -> None:
    # Failing JUnit XML
    bad_junit = tmp_path / "junit.xml"
    bad_junit.write_text(
        '<testsuite tests="5" failures="1" errors="0"></testsuite>',
        encoding="utf-8",
    )
    assert check_junit_tests(bad_junit).status == "FAIL"

    # Failing regression report
    bad_reg = tmp_path / "bad_reg.json"
    bad_reg.write_text(
        json.dumps({"summary": {"overall_average": 0.5, "metrics": {"faithfulness": {"mean": 0.5}}}}),
        encoding="utf-8",
    )
    assert check_regression_gate(bad_reg).status == "FAIL"

    # pip-audit with vulnerability
    vuln_file = tmp_path / "pip-audit.json"
    vuln_file.write_text(
        json.dumps({"dependencies": [{"name": "pkg", "vulns": [{"id": "CVE-2026-0001"}]}]}),
        encoding="utf-8",
    )
    assert check_security_scan(vuln_file).status == "FAIL"

    # Overall readiness returns NOT_READY when required checks fail
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("RAG_API_KEY", raising=False)
    monkeypatch.delenv("RAG_API_KEYS", raising=False)
    result = run_release_readiness(
        junit_path=bad_junit,
        regression_report_path=bad_reg,
        pip_audit_path=vuln_file,
        skip_docker=True,
        obs_db_path=tmp_path / "missing.db",
    )
    assert result["ready"] is False
    assert result["status"] == "NOT_READY"
    assert check_slo_compliance(db_path=tmp_path / "missing.db").status == "UNAVAILABLE"


# --------------------------------------------------
# BACKUP & RESTORE TESTS
# --------------------------------------------------

def test_backup_excludes_secrets_verifies_checksums_and_restores_safely(tmp_path: Path) -> None:
    source_root = tmp_path / "src_project"
    backup_root = tmp_path / "backups"
    restore_root = tmp_path / "restored_project"

    # Create sample data + secrets that MUST be excluded
    (source_root / "data" / "chroma_db").mkdir(parents=True)
    (source_root / "data" / "chroma_db" / "index.bin").write_bytes(b"chroma-vector-bytes")
    (source_root / "reports").mkdir(parents=True)
    (source_root / "reports" / "optimized.json").write_text('{"score": 0.9621}', encoding="utf-8")
    (source_root / "reports" / "debug.log").write_text("do not backup logs", encoding="utf-8")
    (source_root / "config").mkdir(parents=True)
    (source_root / "config" / "slos.json").write_text('{"window_days": 30}', encoding="utf-8")
    (source_root / "config" / "private.key").write_text("SECRET-KEY", encoding="utf-8")
    (source_root / ".env").write_text('GOOGLE_API_KEY="SUPER_SECRET"', encoding="utf-8")

    # Create real SQLite DB
    db_path = source_root / "data" / "observability.db"
    db = ObservabilityDB(db_path)
    db.record_observation(
        request_id="bk-1",
        trace_id="tr-1",
        endpoint="/api/v1/query",
        method="POST",
        status_code=200,
        total_latency_ms=123.0,
    )

    backup_dir, manifest = create_backup(
        source_root=source_root,
        backup_root=backup_root,
        timestamp_label="20261230_test",
    )

    backed_paths = {entry["path"] for entry in manifest["files"]}
    assert "data/chroma_db/index.bin" in backed_paths
    assert "data/observability.db" in backed_paths
    assert "reports/optimized.json" in backed_paths
    assert "config/slos.json" in backed_paths
    # Forbidden / excluded files must NOT appear
    assert ".env" not in backed_paths
    assert "config/private.key" not in backed_paths
    assert "reports/debug.log" not in backed_paths

    # Verify checksums pass
    ok, errors = verify_backup(backup_dir)
    assert ok is True
    assert errors == []

    # Restore refuses without explicit confirmation
    with pytest.raises(PermissionError, match="confirmation"):
        restore_backup(backup_dir, restore_root, confirm=False)

    # Restore succeeds with explicit confirmation and preserves SQLite data
    restore_summary = restore_backup(backup_dir, restore_root, confirm=True)
    assert restore_summary["restored_count"] == 4
    with sqlite3.connect(str(restore_root / "data" / "observability.db")) as conn:
        count = conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
    assert count == 1

    # Tamper detection catches modified backup file
    (backup_dir / "files" / "reports" / "optimized.json").write_text("tampered!", encoding="utf-8")
    ok_after, errors_after = verify_backup(backup_dir)
    assert ok_after is False
    assert any("Checksum mismatch" in err for err in errors_after)


def test_backup_verify_rejects_path_traversal(tmp_path: Path) -> None:
    bdir = tmp_path / "bad_backup"
    (bdir / "files").mkdir(parents=True)
    manifest = {
        "files": [{"path": "../../outside.txt", "sha256": "abc", "size_bytes": 1}]
    }
    (bdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    ok, errors = verify_backup(bdir)
    assert ok is False
    assert any("Unsafe path" in err for err in errors)


# --------------------------------------------------
# ROLLBACK HELPER TESTS
# --------------------------------------------------

def test_rollback_command_validation_and_safety() -> None:
    # Unsafe shell-injection characters rejected
    with pytest.raises(ValueError, match="Invalid target_revision"):
        build_rollback_commands(
            resource_group="rg-prod",
            app_name="rag-api",
            target_revision="bad; rm -rf /",
        )

    # Deactivating target revision rejected
    with pytest.raises(ValueError, match="cannot be the same"):
        build_rollback_commands(
            resource_group="rg-prod",
            app_name="rag-api",
            target_revision="rag-api--sha-abc123",
            deactivate_revision="rag-api--sha-abc123",
        )

    # Dry run succeeds without invoking runner
    assert (
        execute_rollback(
            resource_group="rg-prod",
            app_name="rag-api",
            target_revision="rag-api--sha-abc123",
            execute=False,
        )
        == 0
    )

    # Execute without --confirm refused
    assert (
        execute_rollback(
            resource_group="rg-prod",
            app_name="rag-api",
            target_revision="rag-api--sha-abc123",
            execute=True,
            confirm=False,
        )
        == 1
    )

    # Execute with --confirm runs validated commands and probes health URL
    ran = []

    def fake_runner(cmd):
        ran.append(cmd)
        return 0

    with patch("scripts.rollback_azure.probe_health_url", return_value=True):
        rc = execute_rollback(
            resource_group="rg-prod",
            app_name="rag-api",
            target_revision="rag-api--sha-abc123",
            deactivate_revision="rag-api--sha-def456",
            execute=True,
            confirm=True,
            health_url="https://example.invalid/health",
            runner=fake_runner,
        )
    assert rc == 0
    assert len(ran) == 3
    assert ran[0][0:4] == ["az", "containerapp", "revision", "activate"]
    assert ran[2][0:4] == ["az", "containerapp", "revision", "deactivate"]
