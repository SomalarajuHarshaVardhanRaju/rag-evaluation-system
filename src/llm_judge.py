"""
Module 46: LLM-as-a-Judge Rubric Evaluation, Pairwise Comparison & Calibration.

Supports injectable judge callables so unit tests run offline while live
runs can plug in any configured Gemini judge model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

from src.advanced_evaluation import compute_faithfulness_lexical, compute_token_f1


@dataclass(frozen=True)
class RubricScore:
    quality: float
    groundedness: float
    relevance: float
    correctness: float
    overall: float
    judge_model: str


def score_with_rubric(
    *,
    question: str,
    answer: str,
    ground_truth: str,
    contexts: Sequence[str],
    judge_model: str = "gemini-3.5-flash-lite",
    judge_fn: Optional[Callable[[str, str, str, Sequence[str]], Dict[str, float]]] = None,
) -> RubricScore:
    if judge_fn is not None:
        scores = judge_fn(question, answer, ground_truth, contexts)
        g = float(scores["groundedness"])
        r = float(scores["relevance"])
        c = float(scores["correctness"])
        q = float(scores["quality"])
    else:
        g = compute_faithfulness_lexical(answer, contexts)
        c = compute_token_f1(answer, ground_truth)
        r = compute_token_f1(answer, question)
        q = round((g * 0.4 + c * 0.4 + r * 0.2), 4)

    overall = round((g + r + c + q) / 4.0, 4)
    return RubricScore(
        quality=round(q, 4),
        groundedness=round(g, 4),
        relevance=round(r, 4),
        correctness=round(c, 4),
        overall=overall,
        judge_model=judge_model,
    )


def pairwise_compare(
    *,
    question: str,
    answer_a: str,
    answer_b: str,
    ground_truth: str,
    contexts: Sequence[str],
) -> Dict[str, Any]:
    score_a = score_with_rubric(question=question, answer=answer_a, ground_truth=ground_truth, contexts=contexts)
    score_b = score_with_rubric(question=question, answer=answer_b, ground_truth=ground_truth, contexts=contexts)
    if abs(score_a.overall - score_b.overall) < 1e-4:
        winner = "tie"
    else:
        winner = "A" if score_a.overall > score_b.overall else "B"
    return {
        "winner": winner,
        "score_a": score_a.overall,
        "score_b": score_b.overall,
        "margin": round(abs(score_a.overall - score_b.overall), 4),
    }


def evaluate_judge_calibration(
    judge_scores: Sequence[float],
    human_scores: Sequence[float],
) -> Dict[str, Optional[float]]:
    if len(judge_scores) != len(human_scores) or not judge_scores:
        raise ValueError("judge_scores and human_scores must be non-empty and equal length.")
    n = len(judge_scores)
    mae = sum(abs(j - h) for j, h in zip(judge_scores, human_scores)) / n
    agreement_within_0_2 = sum(1 for j, h in zip(judge_scores, human_scores) if abs(j - h) <= 0.2) / n
    return {
        "samples": float(n),
        "mae": round(mae, 4),
        "agreement_rate_0_2": round(agreement_within_0_2, 4),
    }
