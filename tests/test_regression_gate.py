"""
Offline pytest suite for Module 17: Automated RAG Quality Regression Gate.

All tests run locally using temporary JSON files — zero Gemini API calls.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.regression_gate import (
    ReportLoadError,
    evaluate_report,
    format_gate_report,
    main,
)


def _write_report(tmp_path: Path, payload: dict, filename: str = "report.json") -> Path:
    path = tmp_path / filename
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _make_valid_payload(
    faithfulness=0.95,
    answer_relevancy=0.90,
    context_precision=0.92,
    context_recall=0.95,
    answer_correctness=0.91,
    overall_average=0.926,
) -> dict:
    return {
        "metadata": {
            "timestamp_utc": "2026-12-30T00:00:00+00:00",
            "gemini_model": "gemini-test",
            "total_samples": 8,
        },
        "summary": {
            "total_samples": 8,
            "samples_with_errors": 0,
            "overall_average": overall_average,
            "quality_band": "Excellent",
            "metrics": {
                "faithfulness": {"mean": faithfulness},
                "answer_relevancy": {"mean": answer_relevancy},
                "context_precision": {"mean": context_precision},
                "context_recall": {"mean": context_recall},
                "answer_correctness": {"mean": answer_correctness},
            },
        },
        "results": [],
    }


def test_all_metrics_above_threshold(tmp_path: Path) -> None:
    report_path = _write_report(tmp_path, _make_valid_payload())
    result = evaluate_report(report_path)

    assert result.passed is True
    assert result.failed_checks == []
    assert result.errors == []
    assert "PASS" in format_gate_report(result)
    assert main(["--report", str(report_path)]) == 0


def test_faithfulness_below_threshold(tmp_path: Path) -> None:
    report_path = _write_report(tmp_path, _make_valid_payload(faithfulness=0.82))
    result = evaluate_report(report_path)

    assert result.passed is False
    assert [c.metric for c in result.failed_checks] == ["faithfulness"]
    assert "Faithfulness" in result.errors[0]
    assert main(["--report", str(report_path)]) == 1


def test_context_precision_below_threshold(tmp_path: Path) -> None:
    report_path = _write_report(tmp_path, _make_valid_payload(context_precision=0.60))
    result = evaluate_report(report_path)

    assert result.passed is False
    assert [c.metric for c in result.failed_checks] == ["context_precision"]
    assert "Context Precision" in result.errors[0]
    assert main(["--report", str(report_path)]) == 1


def test_overall_score_below_threshold(tmp_path: Path) -> None:
    report_path = _write_report(tmp_path, _make_valid_payload(overall_average=0.79))
    result = evaluate_report(report_path)

    assert result.passed is False
    assert [c.metric for c in result.failed_checks] == ["overall_score"]
    assert "Overall Score" in result.errors[0]
    assert main(["--report", str(report_path)]) == 1


def test_missing_metric_values(tmp_path: Path) -> None:
    payload = _make_valid_payload()
    del payload["summary"]["metrics"]["context_recall"]
    payload["summary"]["metrics"]["answer_correctness"]["mean"] = None
    report_path = _write_report(tmp_path, payload)

    result = evaluate_report(report_path)

    assert result.passed is False
    failed_metrics = {c.metric for c in result.failed_checks}
    assert failed_metrics == {"context_recall", "answer_correctness"}
    assert all("missing" in err.lower() for err in result.errors)
    assert main(["--report", str(report_path)]) == 1


def test_malformed_json(tmp_path: Path) -> None:
    report_path = tmp_path / "broken.json"
    report_path.write_text("{invalid json content", encoding="utf-8")

    with pytest.raises(ReportLoadError, match="Malformed JSON"):
        evaluate_report(report_path)

    assert main(["--report", str(report_path)]) == 2


def test_missing_report_file(tmp_path: Path) -> None:
    missing_path = tmp_path / "does_not_exist.json"

    with pytest.raises(ReportLoadError, match="not found"):
        evaluate_report(missing_path)

    assert main(["--report", str(missing_path)]) == 2


def test_custom_thresholds_via_cli(tmp_path: Path) -> None:
    report_path = _write_report(
        tmp_path,
        _make_valid_payload(
            faithfulness=0.95,
            answer_relevancy=0.80,
            context_precision=0.90,
            context_recall=0.90,
            answer_correctness=0.90,
            overall_average=0.90,
        ),
    )

    # Fails when requiring a stricter Answer Correctness threshold
    assert (
        main(
            [
                "--report",
                str(report_path),
                "--answer-correctness",
                "0.95",
            ]
        )
        == 1
    )

    # Passes when setting an explicit Answer Relevancy threshold below 0.80
    assert (
        main(
            [
                "--report",
                str(report_path),
                "--answer-relevancy",
                "0.75",
            ]
        )
        == 0
    )


def test_missing_summary_section_raises(tmp_path: Path) -> None:
    report_path = _write_report(tmp_path, {"metadata": {}})

    with pytest.raises(ReportLoadError, match="summary"):
        evaluate_report(report_path)


def test_non_numeric_metric_fails_cleanly(tmp_path: Path) -> None:
    payload = _make_valid_payload()
    payload["summary"]["metrics"]["faithfulness"]["mean"] = "not-a-number"
    report_path = _write_report(tmp_path, payload)

    result = evaluate_report(report_path)
    assert result.passed is False
    assert [c.metric for c in result.failed_checks] == ["faithfulness"]
