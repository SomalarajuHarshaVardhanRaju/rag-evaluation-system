"""
Module 17 (Phase 2): Automated RAG Quality Regression Gate.

Reads the latest RAGAS evaluation JSON report, validates configurable quality
thresholds, prints a clear PASS / FAIL verdict, and exits non-zero on failure
so it can be wired directly into CI/CD pipelines.

Default thresholds:
    - faithfulness       >= 0.90
    - context_precision  >= 0.85
    - context_recall     >= 0.85
    - answer_correctness >= 0.85
    - overall_average    >= 0.85
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPORT_PATH = PROJECT_ROOT / "reports" / "optimized_ragas_evaluation_report.json"

DEFAULT_THRESHOLDS: Dict[str, float] = {
    "faithfulness": 0.90,
    "context_precision": 0.85,
    "context_recall": 0.85,
    "answer_correctness": 0.85,
    "overall_score": 0.85,
}

# Maps friendly threshold keys to display labels
METRIC_LABELS: Dict[str, str] = {
    "faithfulness": "Faithfulness",
    "answer_relevancy": "Answer Relevancy",
    "context_precision": "Context Precision",
    "context_recall": "Context Recall",
    "answer_correctness": "Answer Correctness",
    "overall_score": "Overall Score",
}


class ReportLoadError(Exception):
    """Raised when the evaluation report file is missing or malformed."""


@dataclass
class CheckResult:
    """Outcome of a single metric threshold check."""

    metric: str
    label: str
    threshold: float
    actual: Optional[float]
    passed: bool
    message: str


@dataclass
class GateResult:
    """Aggregated verdict across all regression gate checks."""

    report_path: str
    passed: bool
    checks: List[CheckResult] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def failed_checks(self) -> List[CheckResult]:
        return [check for check in self.checks if not check.passed]


def load_evaluation_report(report_path: str | Path) -> Dict[str, Any]:
    """
    Load and validate the basic structure of a RAGAS evaluation JSON report.

    Raises:
        ReportLoadError: If the file does not exist, cannot be parsed as JSON,
            or does not contain a top-level JSON object with a 'summary' dict.
    """
    path = Path(report_path)
    if not path.exists():
        raise ReportLoadError(f"Evaluation report file not found: {path}")
    if not path.is_file():
        raise ReportLoadError(f"Evaluation report path is not a file: {path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except json.JSONDecodeError as error:
        raise ReportLoadError(
            f"Malformed JSON in evaluation report '{path}': {error}"
        ) from error
    except OSError as error:
        raise ReportLoadError(
            f"Unable to read evaluation report '{path}': {error}"
        ) from error

    if not isinstance(data, dict):
        raise ReportLoadError(
            f"Invalid evaluation report format in '{path}': expected top-level JSON object."
        )

    summary = data.get("summary")
    if not isinstance(summary, dict):
        raise ReportLoadError(
            f"Invalid evaluation report format in '{path}': missing or invalid 'summary' object."
        )

    return data


def _extract_metric_value(summary: Dict[str, Any], metric_key: str) -> Optional[float]:
    """
    Safely read a numeric metric score from the report summary.

    Supports:
        - summary['overall_average'] for 'overall_score'
        - summary['metrics'][metric_key]['mean'] for individual RAGAS metrics
    """
    if metric_key == "overall_score":
        raw_value = summary.get("overall_average")
        # Fallback only if report uses 'overall_score' key directly
        if raw_value is None and "overall_score" in summary:
            raw_value = summary.get("overall_score")
    else:
        metrics = summary.get("metrics")
        if not isinstance(metrics, dict):
            return None
        metric_entry = metrics.get(metric_key)
        if isinstance(metric_entry, dict):
            raw_value = metric_entry.get("mean")
        else:
            raw_value = metric_entry

    if raw_value is None or isinstance(raw_value, bool):
        return None

    try:
        value = float(raw_value)
    except (TypeError, ValueError):
        return None

    if math.isnan(value) or math.isinf(value):
        return None

    return value


def evaluate_report_data(
    report_data: Dict[str, Any],
    thresholds: Optional[Dict[str, float]] = None,
    report_path: str = "<in-memory>",
) -> GateResult:
    """Evaluate parsed evaluation report data against quality thresholds."""
    active_thresholds = dict(DEFAULT_THRESHOLDS if thresholds is None else thresholds)
    summary = report_data.get("summary")
    if not isinstance(summary, dict):
        return GateResult(
            report_path=report_path,
            passed=False,
            errors=["Report is missing a valid 'summary' object."],
            metadata=report_data.get("metadata", {})
            if isinstance(report_data.get("metadata"), dict)
            else {},
        )

    checks: List[CheckResult] = []
    errors: List[str] = []

    for metric_key, threshold in active_thresholds.items():
        label = METRIC_LABELS.get(metric_key, metric_key.replace("_", " ").title())
        actual = _extract_metric_value(summary, metric_key)

        if actual is None:
            message = (
                f"{label} is missing or non-numeric (required >= {threshold:.4f})."
            )
            checks.append(
                CheckResult(
                    metric=metric_key,
                    label=label,
                    threshold=threshold,
                    actual=None,
                    passed=False,
                    message=message,
                )
            )
            errors.append(message)
            continue

        passed = actual >= threshold
        if passed:
            message = f"{label}: {actual:.4f} >= {threshold:.4f} (PASS)"
        else:
            gap = threshold - actual
            message = (
                f"{label}: {actual:.4f} < {threshold:.4f} "
                f"(FAIL, short by {gap:.4f})"
            )
            errors.append(message)

        checks.append(
            CheckResult(
                metric=metric_key,
                label=label,
                threshold=threshold,
                actual=actual,
                passed=passed,
                message=message,
            )
        )

    all_passed = bool(checks) and all(check.passed for check in checks)
    metadata = (
        report_data.get("metadata", {})
        if isinstance(report_data.get("metadata"), dict)
        else {}
    )
    return GateResult(
        report_path=report_path,
        passed=all_passed,
        checks=checks,
        errors=errors,
        metadata=metadata,
    )


def evaluate_report(
    report_path: str | Path = DEFAULT_REPORT_PATH,
    thresholds: Optional[Dict[str, float]] = None,
) -> GateResult:
    """Load an evaluation JSON report from disk and run all threshold checks."""
    data = load_evaluation_report(report_path)
    return evaluate_report_data(
        report_data=data,
        thresholds=thresholds,
        report_path=str(Path(report_path)),
    )


def format_gate_report(result: GateResult) -> str:
    """Format a human-readable PASS/FAIL quality gate summary."""
    separator = "=" * 72
    verdict = "PASS" if result.passed else "FAIL"
    lines = [
        separator,
        f"RAG QUALITY REGRESSION GATE: {verdict}",
        separator,
        f"Report: {result.report_path}",
    ]

    if result.metadata:
        model = result.metadata.get("gemini_model")
        samples = result.metadata.get("total_samples")
        timestamp = result.metadata.get("timestamp_utc")
        if model or samples is not None:
            lines.append(f"Model : {model or 'N/A'} | Samples: {samples if samples is not None else 'N/A'}")
        if timestamp:
            lines.append(f"Run At: {timestamp}")

    lines.extend(
        [
            "-" * 72,
            f"{'Metric':<24} {'Actual':>10} {'Threshold':>11} {'Status':>10}",
            "-" * 72,
        ]
    )

    for check in result.checks:
        actual_text = f"{check.actual:.4f}" if check.actual is not None else "MISSING"
        status_text = "PASS" if check.passed else "FAIL"
        lines.append(
            f"{check.label:<24} {actual_text:>10} {check.threshold:>11.4f} {status_text:>10}"
        )

    lines.append(separator)
    if result.errors:
        lines.append("Failure Details:")
        for error in result.errors:
            lines.append(f"  - {error}")
        lines.append(separator)

    return "\n".join(lines)


def _validate_threshold(raw_value: str) -> float:
    """Argparse validator ensuring threshold lies within [0.0, 1.0]."""
    try:
        value = float(raw_value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            f"Invalid threshold value '{raw_value}': expected a float."
        ) from error

    if not 0.0 <= value <= 1.0:
        raise argparse.ArgumentTypeError(
            f"Threshold must be between 0.0 and 1.0 (got {value})."
        )
    return value


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    """Parse CLI arguments for the regression gate."""
    parser = argparse.ArgumentParser(
        description="Automated RAGAS quality regression gate (Module 17)."
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="Path to the RAGAS evaluation JSON report.",
    )
    parser.add_argument(
        "--faithfulness",
        type=_validate_threshold,
        default=DEFAULT_THRESHOLDS["faithfulness"],
        help="Minimum required Faithfulness score (default: 0.90).",
    )
    parser.add_argument(
        "--context-precision",
        type=_validate_threshold,
        default=DEFAULT_THRESHOLDS["context_precision"],
        help="Minimum required Context Precision score (default: 0.85).",
    )
    parser.add_argument(
        "--context-recall",
        type=_validate_threshold,
        default=DEFAULT_THRESHOLDS["context_recall"],
        help="Minimum required Context Recall score (default: 0.85).",
    )
    parser.add_argument(
        "--answer-correctness",
        type=_validate_threshold,
        default=DEFAULT_THRESHOLDS["answer_correctness"],
        help="Minimum required Answer Correctness score (default: 0.85).",
    )
    parser.add_argument(
        "--overall-score",
        type=_validate_threshold,
        default=DEFAULT_THRESHOLDS["overall_score"],
        help="Minimum required Overall Score (default: 0.85).",
    )
    parser.add_argument(
        "--answer-relevancy",
        type=_validate_threshold,
        default=None,
        help="Optional minimum Answer Relevancy score.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point returning 0 on PASS, 1 on FAIL, 2 on report load error."""
    args = parse_args(argv)

    thresholds: Dict[str, float] = {
        "faithfulness": args.faithfulness,
        "context_precision": args.context_precision,
        "context_recall": args.context_recall,
        "answer_correctness": args.answer_correctness,
        "overall_score": args.overall_score,
    }
    if args.answer_relevancy is not None:
        thresholds["answer_relevancy"] = args.answer_relevancy

    try:
        result = evaluate_report(report_path=args.report, thresholds=thresholds)
    except ReportLoadError as error:
        print("=" * 72, file=sys.stderr)
        print("RAG QUALITY REGRESSION GATE: FAIL", file=sys.stderr)
        print("=" * 72, file=sys.stderr)
        print(f"ERROR: {error}", file=sys.stderr)
        print("=" * 72, file=sys.stderr)
        return 2

    print(format_gate_report(result))
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
