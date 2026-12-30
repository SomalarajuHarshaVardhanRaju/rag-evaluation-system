"""
Module 15: Advanced RAGAS Evaluation System.

Evaluates the RAG pipeline using the modern RAGAS 0.4.x collections API
with Google Gemini as the judge LLM and embedding model.

Supported metrics:
- Faithfulness
- Answer Relevancy
- Context Precision
- Context Recall
- Answer Correctness
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
import ragas
from dotenv import load_dotenv
from google import genai
from openai import AsyncOpenAI
from ragas.embeddings import GoogleEmbeddings
from ragas.llms import llm_factory
from ragas.metrics.collections import (
    AnswerCorrectness,
    AnswerRelevancy,
    ContextPrecision,
    ContextRecall,
    Faithfulness,
)

# Ensure project root is importable when executed directly (e.g., python src/evaluation.py)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.rag_pipeline import extract_text, format_sources, llm as rag_llm, prompt as rag_prompt
from src.retriever import get_retriever

load_dotenv(PROJECT_ROOT / ".env")

logger = logging.getLogger(__name__)

# Gemini OpenAI-compatible endpoint avoids known instructor/google-genai schema
# and HARM_CATEGORY_JAILBREAK compatibility issues while still using Gemini.
GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

DEFAULT_DATASET_PATH = PROJECT_ROOT / "data" / "evaluation_dataset.json"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "reports"
DEFAULT_CSV_NAME = "ragas_evaluation_report.csv"
DEFAULT_JSON_NAME = "ragas_evaluation_report.json"

METRIC_COLUMNS = [
    "faithfulness",
    "answer_relevancy",
    "context_precision",
    "context_recall",
    "answer_correctness",
]

REQUIRED_DATASET_FIELDS = ("question", "ground_truth")


def _get_api_key() -> str:
    """Read and validate GOOGLE_API_KEY from environment."""
    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key or not api_key.strip():
        raise ValueError(
            "GOOGLE_API_KEY is missing in .env. "
            "Please add GOOGLE_API_KEY=<your-key> to the project .env file."
        )
    return api_key.strip()


def _get_gemini_model() -> str:
    """Read the Gemini LLM model name from environment."""
    return os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()


def _get_embedding_model() -> str:
    """Read the Gemini embedding model name from environment."""
    return os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001").strip()


def get_evaluation_clients() -> Tuple[Any, GoogleEmbeddings, AsyncOpenAI]:
    """
    Initialize Gemini evaluation LLM and embedding clients compatible with RAGAS 0.4.x.

    Returns:
        Tuple of (ragas_llm, ragas_embeddings, async_openai_client).
        Caller should close async_openai_client when finished.
    """
    api_key = _get_api_key()
    model_name = _get_gemini_model()
    embedding_model_name = _get_embedding_model()

    logger.info(
        "Initializing RAGAS evaluation clients (LLM=%s, Embeddings=%s)",
        model_name,
        embedding_model_name,
    )

    openai_client = AsyncOpenAI(
        api_key=api_key,
        base_url=GEMINI_OPENAI_BASE_URL,
        timeout=60.0,
        max_retries=1,
    )

    eval_llm = llm_factory(
        model_name,
        provider="openai",
        client=openai_client,
        temperature=0.0,
        max_tokens=4096,
    )

    genai_client = genai.Client(api_key=api_key)
    eval_embeddings = GoogleEmbeddings(
        client=genai_client,
        model=embedding_model_name,
    )

    return eval_llm, eval_embeddings, openai_client


def get_evaluation_metrics(
    eval_llm: Any,
    eval_embeddings: GoogleEmbeddings,
    strictness: int = 3,
) -> Dict[str, Any]:
    """Create the five RAGAS 0.4.x collection metric instances."""
    return {
        "faithfulness": Faithfulness(llm=eval_llm),
        "answer_relevancy": AnswerRelevancy(
            llm=eval_llm,
            embeddings=eval_embeddings,
            strictness=strictness,
        ),
        "context_precision": ContextPrecision(llm=eval_llm),
        "context_recall": ContextRecall(llm=eval_llm),
        "answer_correctness": AnswerCorrectness(
            llm=eval_llm,
            embeddings=eval_embeddings,
        ),
    }


def load_evaluation_dataset(
    dataset_path: str | Path = DEFAULT_DATASET_PATH,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Load and validate the JSON evaluation dataset.

    Expected item schema:
        {
            "id": "eval_001",                  # optional
            "category": "Annual Leave",        # optional
            "question": "...",                 # required
            "ground_truth": "...",             # required
            "expected_contexts": ["..."]       # optional
        }
    """
    path = Path(dataset_path)
    if not path.exists():
        raise FileNotFoundError(f"Evaluation dataset not found: {path}")

    with path.open("r", encoding="utf-8") as handle:
        raw_data = json.load(handle)

    if not isinstance(raw_data, list) or not raw_data:
        raise ValueError(
            f"Evaluation dataset must be a non-empty JSON list: {path}"
        )

    validated: List[Dict[str, Any]] = []
    for index, item in enumerate(raw_data, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Dataset entry #{index} must be a JSON object.")

        for field in REQUIRED_DATASET_FIELDS:
            value = item.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"Dataset entry #{index} is missing non-empty '{field}'."
                )

        expected_contexts = item.get("expected_contexts", [])
        if isinstance(expected_contexts, str):
            expected_contexts = [expected_contexts]
        elif not isinstance(expected_contexts, list):
            raise ValueError(
                f"Dataset entry #{index} field 'expected_contexts' must be a list of strings."
            )

        validated.append(
            {
                "id": str(item.get("id", f"eval_{index:03d}")),
                "category": str(item.get("category", "General")),
                "question": item["question"].strip(),
                "ground_truth": item["ground_truth"].strip(),
                "expected_contexts": [str(ctx) for ctx in expected_contexts],
            }
        )

    if limit is not None:
        if limit <= 0:
            raise ValueError("limit must be a positive integer.")
        validated = validated[:limit]

    logger.info("Loaded %d evaluation sample(s) from %s", len(validated), path)
    return validated


def run_rag_for_question(question: str, top_k: int = 3) -> Dict[str, Any]:
    """
    Execute the existing RAG retrieval and generation components for one question.

    Returns the clean answer text (without the appended citation footer so RAGAS
    scores factual grounding accurately), along with retrieved contexts and sources.
    """
    if not question or not question.strip():
        raise ValueError("Question cannot be empty.")

    retriever = get_retriever(k=top_k)
    documents = retriever.invoke(question)

    if not documents:
        logger.warning("No documents retrieved for question: %s", question)
        return {
            "question": question,
            "answer": "I don't have enough information in the provided documents.",
            "retrieved_contexts": [],
            "sources": [],
        }

    retrieved_contexts = [doc.page_content for doc in documents]
    combined_context = "\n\n".join(retrieved_contexts)

    formatted_prompt = rag_prompt.invoke(
        {
            "context": combined_context,
            "question": question,
        }
    )

    response = rag_llm.invoke(formatted_prompt)
    answer = extract_text(response)
    sources = format_sources(documents)

    return {
        "question": question,
        "answer": answer,
        "retrieved_contexts": retrieved_contexts,
        "sources": sources,
    }


def _extract_numeric_score(result: Any) -> float:
    """Extract and round a float score from a RAGAS MetricResult."""
    value = getattr(result, "value", result)
    score = float(value)
    if score != score:  # NaN check
        raise ValueError("Metric returned NaN score.")
    return round(score, 4)


def _is_retryable_error(error: Exception) -> bool:
    """Detect transient API / rate-limit errors worth retrying."""
    message = str(error).lower()
    retry_signals = (
        "429",
        "rate limit",
        "resource_exhausted",
        "quota",
        "503",
        "500",
        "502",
        "504",
        "timeout",
        "timed out",
        "temporarily unavailable",
        "connection error",
        "overloaded",
    )
    return any(signal in message for signal in retry_signals)


async def _score_with_retry(
    metric_name: str,
    coro_factory: Any,
    max_retries: int = 3,
    base_backoff: float = 2.0,
) -> Tuple[Optional[float], Optional[str]]:
    """Run a single RAGAS metric scoring coroutine with retry and error capture."""
    last_error: Optional[Exception] = None

    for attempt in range(1, max_retries + 1):
        try:
            result = await coro_factory()
            return _extract_numeric_score(result), None
        except Exception as error:
            last_error = error
            if attempt < max_retries and _is_retryable_error(error):
                wait_time = base_backoff * (2 ** (attempt - 1))
                logger.warning(
                    "Metric '%s' failed on attempt %d/%d (%s). Retrying in %.1fs...",
                    metric_name,
                    attempt,
                    max_retries,
                    error,
                    wait_time,
                )
                await asyncio.sleep(wait_time)
            else:
                logger.error(
                    "Metric '%s' failed permanently on attempt %d/%d: %s",
                    metric_name,
                    attempt,
                    max_retries,
                    error,
                )
                break

    return None, f"{metric_name}: {last_error}"


async def _evaluate_single_sample(
    sample: Dict[str, Any],
    metrics: Dict[str, Any],
    top_k: int,
    delay_seconds: float,
    max_retries: int,
) -> Dict[str, Any]:
    """Run RAG generation and all five RAGAS metrics for a single dataset item."""
    question = sample["question"]
    ground_truth = sample["ground_truth"]
    sample_id = sample["id"]

    logger.info("[%s] Running RAG pipeline: %s", sample_id, question)
    rag_output = await asyncio.to_thread(run_rag_for_question, question, top_k)

    answer = rag_output["answer"]
    retrieved_contexts = rag_output["retrieved_contexts"]
    sources = rag_output["sources"]

    # Map each metric to its exact RAGAS 0.4.x ascore() signature.
    metric_calls = {
        "faithfulness": lambda: metrics["faithfulness"].ascore(
            user_input=question,
            response=answer,
            retrieved_contexts=retrieved_contexts,
        ),
        "answer_relevancy": lambda: metrics["answer_relevancy"].ascore(
            user_input=question,
            response=answer,
        ),
        "context_precision": lambda: metrics["context_precision"].ascore(
            user_input=question,
            reference=ground_truth,
            retrieved_contexts=retrieved_contexts,
        ),
        "context_recall": lambda: metrics["context_recall"].ascore(
            user_input=question,
            retrieved_contexts=retrieved_contexts,
            reference=ground_truth,
        ),
        "answer_correctness": lambda: metrics["answer_correctness"].ascore(
            user_input=question,
            response=answer,
            reference=ground_truth,
        ),
    }

    scores: Dict[str, Optional[float]] = {}
    errors: List[str] = []

    for metric_index, metric_name in enumerate(METRIC_COLUMNS):
        if metric_index > 0 and delay_seconds > 0:
            await asyncio.sleep(delay_seconds)

        score, err = await _score_with_retry(
            metric_name=metric_name,
            coro_factory=metric_calls[metric_name],
            max_retries=max_retries,
        )
        scores[metric_name] = score
        if err:
            errors.append(err)
        else:
            logger.info("[%s] %s = %.4f", sample_id, metric_name, score)

    valid_scores = [val for val in scores.values() if val is not None]
    overall_score = (
        round(sum(valid_scores) / len(valid_scores), 4) if valid_scores else None
    )

    return {
        "id": sample_id,
        "category": sample["category"],
        "question": question,
        "ground_truth": ground_truth,
        "answer": answer,
        "sources": sources,
        "expected_contexts": sample["expected_contexts"],
        "retrieved_contexts": retrieved_contexts,
        **scores,
        "overall_score": overall_score,
        "errors": errors,
    }


def classify_quality(score: Optional[float]) -> str:
    """Convert an overall RAGAS score (0.0 - 1.0) into a human-readable band."""
    if score is None:
        return "Unavailable"
    if score >= 0.85:
        return "Excellent"
    if score >= 0.70:
        return "Good"
    if score >= 0.50:
        return "Needs Improvement"
    return "Poor"


def compute_summary(results: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute per-metric summary statistics and overall RAG quality score."""
    metric_summary: Dict[str, Dict[str, Any]] = {}
    valid_metric_means: List[float] = []

    for metric_name in METRIC_COLUMNS:
        values = [
            float(row[metric_name])
            for row in results
            if row.get(metric_name) is not None
        ]
        error_count = len(results) - len(values)

        if values:
            mean_val = round(sum(values) / len(values), 4)
            valid_metric_means.append(mean_val)
            metric_summary[metric_name] = {
                "mean": mean_val,
                "min": round(min(values), 4),
                "max": round(max(values), 4),
                "valid_count": len(values),
                "error_count": error_count,
            }
        else:
            metric_summary[metric_name] = {
                "mean": None,
                "min": None,
                "max": None,
                "valid_count": 0,
                "error_count": error_count,
            }

    overall_average = (
        round(sum(valid_metric_means) / len(valid_metric_means), 4)
        if valid_metric_means
        else None
    )

    return {
        "total_samples": len(results),
        "samples_with_errors": sum(1 for row in results if row.get("errors")),
        "overall_average": overall_average,
        "quality_band": classify_quality(overall_average),
        "metrics": metric_summary,
    }


def save_reports(
    results: Sequence[Dict[str, Any]],
    summary: Dict[str, Any],
    metadata: Dict[str, Any],
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
    csv_filename: str = DEFAULT_CSV_NAME,
    json_filename: str = DEFAULT_JSON_NAME,
) -> Tuple[Path, Path]:
    """Save evaluation results and summary to CSV and JSON files."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    csv_path = out_path / csv_filename
    json_path = out_path / json_filename

    csv_rows: List[Dict[str, Any]] = []
    for row in results:
        csv_rows.append(
            {
                "id": row["id"],
                "category": row["category"],
                "question": row["question"],
                "ground_truth": row["ground_truth"],
                "answer": row["answer"],
                "sources": " | ".join(row.get("sources", [])),
                "expected_contexts": "\n---\n".join(
                    row.get("expected_contexts", [])
                ),
                "retrieved_contexts": "\n---\n".join(
                    row.get("retrieved_contexts", [])
                ),
                **{metric: row.get(metric) for metric in METRIC_COLUMNS},
                "overall_score": row.get("overall_score"),
                "errors": " ; ".join(row.get("errors", [])),
            }
        )

    df = pd.DataFrame(csv_rows)
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")

    payload = {
        "metadata": metadata,
        "summary": summary,
        "results": list(results),
    }
    with json_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)

    logger.info("Saved CSV report to %s", csv_path)
    logger.info("Saved JSON report to %s", json_path)
    return csv_path, json_path


async def _run_evaluation_async(
    dataset_path: str | Path = DEFAULT_DATASET_PATH,
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
    top_k: int = 3,
    limit: Optional[int] = None,
    strictness: int = 3,
    delay_seconds: float = 0.5,
    max_retries: int = 3,
) -> Dict[str, Any]:
    """Execute the complete RAGAS evaluation pipeline asynchronously."""
    start_time = time.perf_counter()

    dataset = load_evaluation_dataset(dataset_path=dataset_path, limit=limit)
    eval_llm, eval_embeddings, openai_client = get_evaluation_clients()
    metrics = get_evaluation_metrics(
        eval_llm=eval_llm,
        eval_embeddings=eval_embeddings,
        strictness=strictness,
    )

    results: List[Dict[str, Any]] = []
    try:
        total = len(dataset)
        for index, sample in enumerate(dataset, start=1):
            logger.info("Evaluating sample %d/%d (%s)", index, total, sample["id"])
            try:
                sample_result = await _evaluate_single_sample(
                    sample=sample,
                    metrics=metrics,
                    top_k=top_k,
                    delay_seconds=delay_seconds,
                    max_retries=max_retries,
                )
            except Exception as error:
                logger.exception(
                    "Fatal error while evaluating sample '%s': %s",
                    sample["id"],
                    error,
                )
                sample_result = {
                    "id": sample["id"],
                    "category": sample["category"],
                    "question": sample["question"],
                    "ground_truth": sample["ground_truth"],
                    "answer": "",
                    "sources": [],
                    "expected_contexts": sample["expected_contexts"],
                    "retrieved_contexts": [],
                    **{metric: None for metric in METRIC_COLUMNS},
                    "overall_score": None,
                    "errors": [f"sample_error: {error}"],
                }

            results.append(sample_result)
            if index < total and delay_seconds > 0:
                await asyncio.sleep(delay_seconds)
    finally:
        await openai_client.close()

    duration_seconds = round(time.perf_counter() - start_time, 2)
    summary = compute_summary(results)
    metadata = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "ragas_version": getattr(ragas, "__version__", "unknown"),
        "gemini_model": _get_gemini_model(),
        "gemini_embedding_model": _get_embedding_model(),
        "dataset_path": str(Path(dataset_path)),
        "total_samples": len(dataset),
        "top_k": top_k,
        "strictness": strictness,
        "duration_seconds": duration_seconds,
    }

    csv_path, json_path = save_reports(
        results=results,
        summary=summary,
        metadata=metadata,
        output_dir=output_dir,
    )

    return {
        "metadata": metadata,
        "summary": summary,
        "results": results,
        "csv_path": str(csv_path),
        "json_path": str(json_path),
    }


def evaluate_rag(
    dataset_path: str | Path = DEFAULT_DATASET_PATH,
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
    top_k: int = 3,
    limit: Optional[int] = None,
    strictness: int = 3,
    delay_seconds: float = 0.5,
    max_retries: int = 3,
) -> Dict[str, Any]:
    """
    Synchronous entry point to run the full RAGAS evaluation pipeline.

    Returns a dictionary containing:
        - metadata
        - summary
        - results
        - csv_path
        - json_path
    """
    return asyncio.run(
        _run_evaluation_async(
            dataset_path=dataset_path,
            output_dir=output_dir,
            top_k=top_k,
            limit=limit,
            strictness=strictness,
            delay_seconds=delay_seconds,
            max_retries=max_retries,
        )
    )


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    output = evaluate_rag()
    print("\nOverall Summary:")
    print(json.dumps(output["summary"], indent=2))
    print(f"\nCSV report:  {output['csv_path']}")
    print(f"JSON report: {output['json_path']}")
