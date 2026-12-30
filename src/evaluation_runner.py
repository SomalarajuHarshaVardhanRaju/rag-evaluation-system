"""
CLI Runner for Module 15: Advanced RAGAS Evaluation System.

Usage (from project root):
    python -m src.evaluation_runner
    python src/evaluation_runner.py --top-k 4 --limit 3
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any, Dict, Optional

# Ensure project root is importable when executed directly
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.evaluation import (
    DEFAULT_DATASET_PATH,
    DEFAULT_OUTPUT_DIR,
    METRIC_COLUMNS,
    evaluate_rag,
)


def configure_logging(output_dir: Path, log_level: str = "INFO") -> Path:
    """Configure console and file logging for the evaluation run."""
    output_dir.mkdir(parents=True, exist_ok=True)
    log_path = output_dir / "ragas_evaluation.log"

    numeric_level = getattr(logging, log_level.upper(), logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)
    root_logger.handlers.clear()

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(formatter)

    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)

    # Reduce noisy third-party HTTP logs
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)

    return log_path


def _format_score(value: Optional[float]) -> str:
    """Format a nullable metric score nicely for terminal display."""
    return f"{value:.4f}" if value is not None else "  N/A "


def print_summary_report(report: Dict[str, Any]) -> None:
    """Print a clean, readable summary of RAGAS evaluation results."""
    metadata = report["metadata"]
    summary = report["summary"]
    results = report["results"]

    separator = "=" * 78
    print("\n" + separator)
    print("ADVANCED RAGAS EVALUATION REPORT SUMMARY")
    print(separator)
    print(f"RAGAS Version    : {metadata['ragas_version']}")
    print(f"Judge LLM        : {metadata['gemini_model']}")
    print(f"Embedding Model  : {metadata['gemini_embedding_model']}")
    print(f"Dataset          : {metadata['dataset_path']}")
    print(f"Samples Evaluated: {summary['total_samples']} (top_k={metadata['top_k']})")
    print(f"Samples w/ Errors: {summary['samples_with_errors']}")
    print(f"Duration         : {metadata['duration_seconds']:.2f}s")
    print("-" * 78)
    print(f"{'Metric':<24} {'Mean':>8} {'Min':>8} {'Max':>8} {'Valid':>7} {'Errors':>7}")
    print("-" * 78)

    for metric_name in METRIC_COLUMNS:
        stats = summary["metrics"][metric_name]
        display_name = metric_name.replace("_", " ").title()
        print(
            f"{display_name:<24} "
            f"{_format_score(stats['mean']):>8} "
            f"{_format_score(stats['min']):>8} "
            f"{_format_score(stats['max']):>8} "
            f"{stats['valid_count']:>7} "
            f"{stats['error_count']:>7}"
        )

    print("-" * 78)
    print(
        f"{'OVERALL SCORE':<24} "
        f"{_format_score(summary['overall_average']):>8}   "
        f"Band: {summary['quality_band']}"
    )
    print(separator)

    print("\nPer-Question Scores:")
    print(f"{'ID':<10} {'Category':<24} {'Faith.':>7} {'Relev.':>7} {'Prec.':>7} {'Recall':>7} {'Corr.':>7} {'Avg':>7}")
    print("-" * 82)
    for row in results:
        category = row["category"][:22]
        print(
            f"{row['id']:<10} "
            f"{category:<24} "
            f"{_format_score(row.get('faithfulness')):>7} "
            f"{_format_score(row.get('answer_relevancy')):>7} "
            f"{_format_score(row.get('context_precision')):>7} "
            f"{_format_score(row.get('context_recall')):>7} "
            f"{_format_score(row.get('answer_correctness')):>7} "
            f"{_format_score(row.get('overall_score')):>7}"
        )

    print("\nGenerated Files:")
    print(f"  CSV Report : {report['csv_path']}")
    print(f"  JSON Report: {report['json_path']}")
    print(separator + "\n")


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Run the Advanced RAGAS Evaluation Pipeline (Module 15)."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help="Path to the evaluation dataset JSON file.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory where CSV, JSON, and log files are saved.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=3,
        help="Number of chunks to retrieve per question from ChromaDB.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional limit on the number of dataset questions to evaluate.",
    )
    parser.add_argument(
        "--strictness",
        type=int,
        default=3,
        help="Number of generated questions for Answer Relevancy scoring.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Delay in seconds between metric API calls to reduce rate limiting.",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        help="Maximum retry attempts for transient API errors.",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity level.",
    )
    return parser.parse_args()


def main() -> int:
    """Entry point for CLI execution."""
    args = parse_args()
    log_path = configure_logging(args.output_dir, args.log_level)
    logger = logging.getLogger(__name__)

    logger.info("Starting Module 15: Advanced RAGAS Evaluation System")
    try:
        report = evaluate_rag(
            dataset_path=args.dataset,
            output_dir=args.output_dir,
            top_k=args.top_k,
            limit=args.limit,
            strictness=args.strictness,
            delay_seconds=args.delay,
            max_retries=args.max_retries,
        )
        print_summary_report(report)
        print(f"Log File   : {log_path}\n")
        return 0
    except Exception as error:
        logger.exception("RAGAS evaluation pipeline failed: %s", error)
        print(f"\nEvaluation failed: {error}", file=sys.stderr)
        print(f"See log file for details: {log_path}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
