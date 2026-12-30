"""
Module 37: Cost Optimization Engine.

Builds on `src/cost_analytics.py` with:
- Session/daily token budget enforcement
- Smart model routing (simple queries -> fast model, complex -> reasoning model)
- Context compression (truncating redundant whitespace/chunks safely)
- Actionable cost optimization recommendations
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from src.advanced_rag import detect_query_intent
from src.cost_analytics import estimate_token_count


@dataclass
class BudgetStatus:
    allowed: bool
    used_tokens: int
    budget_tokens: int
    remaining_tokens: int


class TokenBudgetManager:
    """Tracks per-session token consumption and enforces configurable limits."""

    def __init__(self, session_budget_tokens: int = 50_000) -> None:
        self.session_budget_tokens = max(1, session_budget_tokens)
        self._usage: Dict[str, int] = {}

    def record(self, session_id: str, tokens: int) -> BudgetStatus:
        used = self._usage.get(session_id, 0) + max(0, int(tokens))
        self._usage[session_id] = used
        remaining = max(0, self.session_budget_tokens - used)
        return BudgetStatus(
            allowed=used <= self.session_budget_tokens,
            used_tokens=used,
            budget_tokens=self.session_budget_tokens,
            remaining_tokens=remaining,
        )

    def can_spend(self, session_id: str, estimated_tokens: int) -> bool:
        return (self._usage.get(session_id, 0) + max(0, estimated_tokens)) <= self.session_budget_tokens


def route_model_for_query(
    query: str,
    *,
    fast_model: str = "gemini-3.5-flash-lite",
    balanced_model: str = "gemini-2.5-flash",
    reasoning_model: str = "gemini-2.5-pro",
) -> str:
    """Route queries to the most cost-effective model matching task complexity."""
    intent = detect_query_intent(query)
    if intent in ("comparison", "multi_part"):
        return reasoning_model
    if intent in ("procedural", "summary"):
        return balanced_model
    return fast_model


def compress_context(contexts: Sequence[str], max_tokens: int = 1200) -> str:
    """Trim redundant whitespace and keep highest-ranked chunks within `max_tokens`."""
    kept: List[str] = []
    used = 0
    for chunk in contexts:
        cleaned = " ".join((chunk or "").split())
        if not cleaned:
            continue
        est = estimate_token_count(cleaned)
        if used + est > max_tokens:
            if not kept:
                # Preserve truncated lead chunk so context is never empty
                kept.append(cleaned[: max(100, max_tokens * 3)])
            break
        kept.append(cleaned)
        used += est
    return "\n\n".join(kept)


def generate_cost_recommendations(summary: Dict[str, Any]) -> List[str]:
    """Produce data-driven cost optimization recommendations from observability metrics."""
    recs: List[str] = []
    avg_tokens = summary.get("avg_tokens_per_request") or 0
    cache_hit_rate = summary.get("cache_hit_rate")
    unpriced = summary.get("unpriced_records", 0)

    if unpriced > 0:
        recs.append("Configure model billing rates in config/pricing.json to enable live USD tracking.")
    if avg_tokens > 2500:
        recs.append("Enable context compression or reduce top_k to lower average input token cost.")
    if cache_hit_rate is not None and cache_hit_rate < 0.2:
        recs.append("Tune semantic cache similarity threshold or increase TTL to raise cache hit rate.")
    if not recs:
        recs.append("Token usage and routing configuration appear well-optimized for current traffic.")
    return recs
