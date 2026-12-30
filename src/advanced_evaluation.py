"""
Module 27: Advanced RAG Evaluation, Custom Metrics & Experiment Tracking.

Complements the existing RAGAS 0.4.4 pipeline (`src/evaluation.py`) with:
- Deterministic retrieval quality metrics: Hit@K, MRR, NDCG@K
- Context relevance, faithfulness/grounding, answer correctness (token F1)
- Hallucination detection (unsupported numbers/entities relative to context)
- Experiment tracking (append-only JSONL), comparison, and CSV/JSON/HTML reports
"""

from __future__ import annotations

import csv
import html
import json
import math
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.retriever import tokenize

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXPERIMENTS_PATH = PROJECT_ROOT / "reports" / "evaluation_experiments.jsonl"

_NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?\b")


def compute_hit_at_k(retrieved_ids: Sequence[str], relevant_ids: Sequence[str], k: int) -> float:
    if not relevant_ids:
        return 0.0
    rel_set = set(relevant_ids)
    return 1.0 if any(doc_id in rel_set for doc_id in retrieved_ids[:k]) else 0.0


def compute_mrr(retrieved_ids: Sequence[str], relevant_ids: Sequence[str]) -> float:
    rel_set = set(relevant_ids)
    for rank, doc_id in enumerate(retrieved_ids, start=1):
        if doc_id in rel_set:
            return round(1.0 / rank, 4)
    return 0.0


def compute_ndcg_at_k(retrieved_ids: Sequence[str], relevant_ids: Sequence[str], k: int) -> float:
    rel_set = set(relevant_ids)
    if not rel_set:
        return 0.0
    dcg = 0.0
    for rank, doc_id in enumerate(retrieved_ids[:k], start=1):
        if doc_id in rel_set:
            dcg += 1.0 / math.log2(rank + 1)
    ideal_hits = min(len(rel_set), k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return round(dcg / idcg, 4) if idcg > 0 else 0.0


def compute_token_f1(prediction: str, reference: str) -> float:
    pred_tokens = tokenize(prediction, remove_stopwords=True)
    ref_tokens = tokenize(reference, remove_stopwords=True)
    if not pred_tokens and not ref_tokens:
        return 1.0
    if not pred_tokens or not ref_tokens:
        return 0.0
    pred_set = set(pred_tokens)
    ref_set = set(ref_tokens)
    overlap = len(pred_set & ref_set)
    if overlap == 0:
        return 0.0
    precision = overlap / len(pred_set)
    recall = overlap / len(ref_set)
    return round((2 * precision * recall) / (precision + recall), 4)


def compute_context_relevance(question: str, contexts: Sequence[str]) -> float:
    q_tokens = set(tokenize(question, remove_stopwords=True))
    if not q_tokens or not contexts:
        return 0.0
    ctx_tokens = set(tokenize(" ".join(contexts), remove_stopwords=True))
    return round(len(q_tokens & ctx_tokens) / len(q_tokens), 4)


def compute_faithfulness_lexical(answer: str, contexts: Sequence[str]) -> float:
    ans_tokens = set(tokenize(answer, remove_stopwords=True))
    if not ans_tokens:
        return 1.0
    ctx_tokens = set(tokenize(" ".join(contexts), remove_stopwords=True))
    if not ctx_tokens:
        return 0.0
    return round(len(ans_tokens & ctx_tokens) / len(ans_tokens), 4)


def detect_hallucinations(answer: str, contexts: Sequence[str]) -> Dict[str, Any]:
    """
    Flag numeric claims or low-grounding statements not present in retrieved context.
    """
    ctx_text = " ".join(contexts)
    ctx_nums = {n.replace(",", "") for n in _NUMBER_RE.findall(ctx_text)}
    ans_nums = {n.replace(",", "") for n in _NUMBER_RE.findall(answer)}
    unsupported_numbers = sorted(ans_nums - ctx_nums)
    grounding_score = compute_faithfulness_lexical(answer, contexts)
    hallucinated = bool(unsupported_numbers) or grounding_score < 0.35
    return {
        "hallucination_detected": hallucinated,
        "unsupported_numbers": unsupported_numbers,
        "grounding_score": grounding_score,
    }


@dataclass
class EvaluationExperiment:
    experiment_id: str
    name: str
    metrics: Dict[str, float]
    metadata: Dict[str, Any]
    timestamp_utc: str


def evaluate_benchmark_cases(
    cases: Sequence[Dict[str, Any]],
    *,
    k: int = 3,
) -> Dict[str, Any]:
    """
    Evaluate a list of benchmark dicts with keys:
      question, answer, ground_truth, contexts, retrieved_ids?, relevant_ids?
    """
    per_case: List[Dict[str, Any]] = []
    for idx, case in enumerate(cases, start=1):
        question = case["question"]
        answer = case["answer"]
        gt = case["ground_truth"]
        contexts = case.get("contexts", [])
        ret_ids = case.get("retrieved_ids", [])
        rel_ids = case.get("relevant_ids", [])

        hallu = detect_hallucinations(answer, contexts)
        row = {
            "id": case.get("id", f"case_{idx:03d}"),
            "context_relevance": compute_context_relevance(question, contexts),
            "faithfulness_lexical": compute_faithfulness_lexical(answer, contexts),
            "answer_correctness_f1": compute_token_f1(answer, gt),
            "hallucination_detected": hallu["hallucination_detected"],
            "hit_at_k": compute_hit_at_k(ret_ids, rel_ids, k) if rel_ids else None,
            "mrr": compute_mrr(ret_ids, rel_ids) if rel_ids else None,
            "ndcg_at_k": compute_ndcg_at_k(ret_ids, rel_ids, k) if rel_ids else None,
        }
        per_case.append(row)

    def _avg(key: str) -> Optional[float]:
        vals = [float(r[key]) for r in per_case if r.get(key) is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    summary = {
        "total_cases": len(per_case),
        "context_relevance": _avg("context_relevance"),
        "faithfulness_lexical": _avg("faithfulness_lexical"),
        "answer_correctness_f1": _avg("answer_correctness_f1"),
        "hallucination_rate": round(
            sum(1 for r in per_case if r["hallucination_detected"]) / len(per_case), 4
        )
        if per_case
        else 0.0,
        "hit_at_k": _avg("hit_at_k"),
        "mrr": _avg("mrr"),
        "ndcg_at_k": _avg("ndcg_at_k"),
    }
    return {"summary": summary, "cases": per_case}


def record_experiment(
    name: str,
    metrics: Dict[str, Any],
    metadata: Optional[Dict[str, Any]] = None,
    experiments_path: Path = DEFAULT_EXPERIMENTS_PATH,
) -> EvaluationExperiment:
    exp = EvaluationExperiment(
        experiment_id=f"exp_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')}",
        name=name,
        metrics={k: float(v) for k, v in metrics.items() if isinstance(v, (int, float))},
        metadata=metadata or {},
        timestamp_utc=datetime.now(timezone.utc).isoformat(),
    )
    experiments_path.parent.mkdir(parents=True, exist_ok=True)
    with experiments_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(exp), ensure_ascii=False) + "\n")
    return exp


def load_experiments(experiments_path: Path = DEFAULT_EXPERIMENTS_PATH) -> List[Dict[str, Any]]:
    if not experiments_path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in experiments_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def compare_experiments(baseline: Dict[str, Any], candidate: Dict[str, Any]) -> Dict[str, Dict[str, Optional[float]]]:
    keys = sorted(set(baseline.get("metrics", {})) | set(candidate.get("metrics", {})))
    diff: Dict[str, Dict[str, Optional[float]]] = {}
    for key in keys:
        b = baseline.get("metrics", {}).get(key)
        c = candidate.get("metrics", {}).get(key)
        delta = round(float(c) - float(b), 4) if (b is not None and c is not None) else None
        diff[key] = {"baseline": b, "candidate": c, "delta": delta}
    return diff


def export_evaluation_reports(
    eval_result: Dict[str, Any],
    output_dir: Path,
    prefix: str = "advanced_evaluation",
) -> Dict[str, str]:
    """Export evaluation results to JSON, CSV, and self-contained HTML."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{prefix}.json"
    csv_path = output_dir / f"{prefix}.csv"
    html_path = output_dir / f"{prefix}.html"

    json_path.write_text(json.dumps(eval_result, indent=2, ensure_ascii=False), encoding="utf-8")

    cases = eval_result.get("cases", [])
    if cases:
        fieldnames = list(cases[0].keys())
        with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(cases)
    else:
        csv_path.write_text("", encoding="utf-8-sig")

    summary = eval_result.get("summary", {})
    summary_rows = "".join(
        f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>"
        for k, v in summary.items()
    )
    html_content = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>RAG Evaluation Report</title>"
        "<style>body{font-family:sans-serif;margin:24px}table{border-collapse:collapse;width:480px}"
        "td,th{border:1px solid #ccc;padding:6px 10px;text-align:left}</style></head><body>"
        f"<h1>RAG Evaluation Report</h1><table><tr><th>Metric</th><th>Value</th></tr>{summary_rows}</table>"
        "</body></html>"
    )
    html_path.write_text(html_content, encoding="utf-8")

    return {"json": str(json_path), "csv": str(csv_path), "html": str(html_path)}
