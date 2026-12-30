"""
Module 25: Service Level Indicator (SLI) & SLO Evaluation Engine.

Reads configurable targets from `config/slos.json`, computes SLIs directly from
real telemetry stored in `ObservabilityDB`, calculates error budgets, and flags
SLO breaches. Never fabricates missing measurements — returns `status="NO_DATA"`
when telemetry is unavailable or has zero matching observations.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SLO_CONFIG_PATH = PROJECT_ROOT / "config" / "slos.json"

from src.observability_config import get_observability_settings


def _percentile(sorted_values: Sequence[float], pct: float) -> Optional[float]:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(float(sorted_values[0]), 2)
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return round(float(sorted_values[lo]), 2)
    weight = rank - lo
    return round(float(sorted_values[lo] + weight * (sorted_values[hi] - sorted_values[lo])), 2)


@dataclass(frozen=True)
class SLOEvaluation:
    """Computed status for a single Service Level Objective."""

    name: str
    description: str
    unit: str
    comparator: str
    target: float
    actual: Optional[float]
    sample_count: int
    status: str  # "PASS" | "BREACH" | "NO_DATA"
    error_budget_total: Optional[float]
    error_budget_consumed_pct: Optional[float]
    error_budget_remaining_pct: Optional[float]


def load_slo_config(config_path: Optional[str | Path] = None) -> Dict[str, Any]:
    """Load SLO window and targets from JSON configuration."""
    path = Path(config_path) if config_path else DEFAULT_SLO_CONFIG_PATH
    if not path.exists():
        raise FileNotFoundError(f"SLO configuration file not found: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("slos"), dict):
        raise ValueError(f"Invalid SLO configuration format in {path}")
    return raw


def _compute_sli_measurements(
    db_path: Path,
    window_start_iso: str,
) -> Dict[str, tuple[Optional[float], int]]:
    """
    Query raw SLI measurements from SQLite observability DB.

    Returns mapping: sli_name -> (actual_value_or_None, sample_count).
    """
    if not db_path.exists():
        return {
            "api_availability": (None, 0),
            "http_5xx_error_rate": (None, 0),
            "p95_request_latency_ms": (None, 0),
            "rag_response_success_rate": (None, 0),
            "gemini_dependency_success_rate": (None, 0),
        }

    try:
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            req_rows = conn.execute(
                """
                SELECT endpoint, status_code, total_latency_ms
                FROM requests
                WHERE timestamp_utc >= ?
                """,
                (window_start_iso,),
            ).fetchall()

            span_rows = conn.execute(
                """
                SELECT status
                FROM trace_spans
                WHERE operation_name = 'llm_generation' AND start_time_utc >= ?
                """,
                (window_start_iso,),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {
            "api_availability": (None, 0),
            "http_5xx_error_rate": (None, 0),
            "p95_request_latency_ms": (None, 0),
            "rag_response_success_rate": (None, 0),
            "gemini_dependency_success_rate": (None, 0),
        }

    # 1 & 2. API availability & HTTP 5xx error rate
    total_http = len(req_rows)
    if total_http > 0:
        count_5xx = sum(1 for row in req_rows if int(row["status_code"]) >= 500)
        err_5xx_rate = round(count_5xx / total_http, 6)
        availability = round(1.0 - err_5xx_rate, 6)
    else:
        err_5xx_rate = None
        availability = None

    # 3. P95 latency across /api/v1/*
    api_latencies = sorted(
        float(row["total_latency_ms"])
        for row in req_rows
        if str(row["endpoint"]).startswith("/api/v1/")
    )
    p95_latency = _percentile(api_latencies, 95)

    # 4. RAG response success rate (/api/v1/query and /api/v1/chat)
    rag_rows = [
        row
        for row in req_rows
        if str(row["endpoint"]) in ("/api/v1/query", "/api/v1/chat")
    ]
    if rag_rows:
        rag_ok = sum(1 for row in rag_rows if int(row["status_code"]) == 200)
        rag_success_rate = round(rag_ok / len(rag_rows), 6)
    else:
        rag_success_rate = None

    # 5. Gemini dependency success rate (llm_generation spans)
    if span_rows:
        gemini_ok = sum(1 for row in span_rows if str(row["status"]).upper() == "OK")
        gemini_success_rate = round(gemini_ok / len(span_rows), 6)
    else:
        gemini_success_rate = None

    return {
        "api_availability": (availability, total_http),
        "http_5xx_error_rate": (err_5xx_rate, total_http),
        "p95_request_latency_ms": (p95_latency, len(api_latencies)),
        "rag_response_success_rate": (rag_success_rate, len(rag_rows)),
        "gemini_dependency_success_rate": (gemini_success_rate, len(span_rows)),
    }


def _evaluate_single_slo(
    name: str,
    spec: Dict[str, Any],
    actual: Optional[float],
    sample_count: int,
) -> SLOEvaluation:
    description = str(spec.get("description", name))
    unit = str(spec.get("unit", "ratio"))
    comparator = str(spec.get("comparator", ">="))
    target = float(spec["target"])

    if actual is None or sample_count == 0:
        return SLOEvaluation(
            name=name,
            description=description,
            unit=unit,
            comparator=comparator,
            target=target,
            actual=None,
            sample_count=0,
            status="NO_DATA",
            error_budget_total=None,
            error_budget_consumed_pct=None,
            error_budget_remaining_pct=None,
        )

    if comparator == ">=":
        compliant = actual >= target
        if unit == "ratio":
            budget_total = max(0.0, 1.0 - target)
            bad_fraction = max(0.0, 1.0 - actual)
            consumed_pct = (bad_fraction / budget_total) * 100.0 if budget_total > 0 else (0.0 if compliant else 100.0)
            remaining_pct = max(0.0, 100.0 - consumed_pct)
        else:
            budget_total = None
            consumed_pct = None
            remaining_pct = None
    elif comparator == "<=":
        compliant = actual <= target
        if unit == "ratio":
            budget_total = max(0.0, target)
            consumed_pct = (actual / budget_total) * 100.0 if budget_total > 0 else (0.0 if compliant else 100.0)
            remaining_pct = max(0.0, 100.0 - consumed_pct)
        else:
            budget_total = None
            consumed_pct = None
            remaining_pct = None
    else:
        raise ValueError(f"Unsupported SLO comparator '{comparator}' for '{name}'.")

    return SLOEvaluation(
        name=name,
        description=description,
        unit=unit,
        comparator=comparator,
        target=target,
        actual=actual,
        sample_count=sample_count,
        status="PASS" if compliant else "BREACH",
        error_budget_total=round(budget_total, 6) if budget_total is not None else None,
        error_budget_consumed_pct=round(consumed_pct, 2) if consumed_pct is not None else None,
        error_budget_remaining_pct=round(remaining_pct, 2) if remaining_pct is not None else None,
    )


def evaluate_slos(
    *,
    db_path: Optional[str | Path] = None,
    config_path: Optional[str | Path] = None,
    window_days: Optional[int] = None,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Evaluate all configured SLOs and return a structured JSON-serializable report."""
    config = load_slo_config(config_path)
    resolved_window = int(window_days if window_days is not None else config.get("window_days", 30))
    resolved_db = Path(db_path) if db_path else get_observability_settings().db_path
    ref_time = now_utc or datetime.now(timezone.utc)
    window_start = ref_time - timedelta(days=resolved_window)

    measurements = _compute_sli_measurements(resolved_db, window_start.isoformat())
    evaluations: List[SLOEvaluation] = []
    for name, spec in config["slos"].items():
        actual, count = measurements.get(name, (None, 0))
        evaluations.append(_evaluate_single_slo(name, spec, actual, count))

    has_breach = any(item.status == "BREACH" for item in evaluations)
    has_data = any(item.status != "NO_DATA" for item in evaluations)
    overall_status = "BREACH" if has_breach else ("PASS" if has_data else "NO_DATA")

    return {
        "evaluated_at_utc": ref_time.isoformat(),
        "window_days": resolved_window,
        "window_start_utc": window_start.isoformat(),
        "db_path": str(resolved_db),
        "db_exists": resolved_db.exists(),
        "overall_status": overall_status,
        "breaches": [item.name for item in evaluations if item.status == "BREACH"],
        "unavailable": [item.name for item in evaluations if item.status == "NO_DATA"],
        "slos": [asdict(item) for item in evaluations],
    }


def _print_table(report: Dict[str, Any]) -> None:
    sep = "=" * 84
    print(sep)
    print(f"SLO COMPLIANCE REPORT — STATUS: {report['overall_status']} (window={report['window_days']}d)")
    print(sep)
    print(f"{'SLI':<32} {'Actual':>10} {'Target':>12} {'Budget Left':>12} {'Status':>10}")
    print("-" * 84)
    for item in report["slos"]:
        if item["actual"] is None:
            actual_str = "NO DATA"
        elif item["unit"] == "ratio":
            actual_str = f"{item['actual'] * 100:.2f}%"
        else:
            actual_str = f"{item['actual']:.1f}ms"

        target_str = (
            f"{item['comparator']} {item['target'] * 100:.2f}%"
            if item["unit"] == "ratio"
            else f"{item['comparator']} {item['target']:.0f}ms"
        )
        budget_str = (
            f"{item['error_budget_remaining_pct']:.1f}%"
            if item["error_budget_remaining_pct"] is not None
            else "N/A"
        )
        print(
            f"{item['name']:<32} {actual_str:>10} {target_str:>12} {budget_str:>12} {item['status']:>10}"
        )
    print(sep)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate RAG system SLO compliance.")
    parser.add_argument("--db", type=Path, default=None, help="Path to SQLite observability DB.")
    parser.add_argument("--config", type=Path, default=None, help="Path to config/slos.json.")
    parser.add_argument("--window-days", type=int, default=None, help="Evaluation window in days.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    args = parser.parse_args(argv)

    report = evaluate_slos(
        db_path=args.db,
        config_path=args.config,
        window_days=args.window_days,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_table(report)

    return 1 if report["overall_status"] == "BREACH" else 0


if __name__ == "__main__":
    raise SystemExit(main())
