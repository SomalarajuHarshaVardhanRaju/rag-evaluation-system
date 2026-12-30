"""
Module 19: Token Usage Analytics & Configurable LLM Cost Calculation.

- Prefers actual token counts returned by Gemini (`usage_metadata` /
  `response_metadata`).
- Falls back to `tiktoken` estimation (or conservative char-based estimate)
  ONLY when actual counts are unavailable, explicitly tagging `token_source="estimated"`.
- Calculates costs strictly from configured rates (`config/pricing.json` or
  `GEMINI_INPUT_PRICE_PER_1M_TOKENS` / `GEMINI_OUTPUT_PRICE_PER_1M_TOKENS`).
  Never fabricates prices when rates are unconfigured.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal, Optional

from src.observability_config import (
    ObservabilitySettings,
    resolve_model_pricing,
)

TokenSource = Literal["actual", "estimated"]

try:
    import tiktoken

    _ENCODING = tiktoken.get_encoding("cl100k_base")
except Exception:
    _ENCODING = None


@dataclass(frozen=True)
class TokenUsageRecord:
    """Structured token count record for a single LLM invocation or request."""

    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    token_source: TokenSource


@dataclass(frozen=True)
class CostRecord:
    """Structured estimated cost calculation derived from configured rates."""

    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    input_price_per_1m_tokens: Optional[float]
    output_price_per_1m_tokens: Optional[float]
    input_cost_usd: Optional[float]
    output_cost_usd: Optional[float]
    total_cost_usd: Optional[float]
    pricing_configured: bool


def estimate_token_count(text: str) -> int:
    """Estimate token count locally using tiktoken (fallback: chars / 4)."""
    if not text:
        return 0
    if _ENCODING is not None:
        return len(_ENCODING.encode(text))
    return max(1, math.ceil(len(text) / 4))


def _extract_actual_counts(response: Any) -> Optional[tuple[int, int, int]]:
    """Extract (input_tokens, output_tokens, total_tokens) if reported by provider."""
    usage = getattr(response, "usage_metadata", None)
    if isinstance(usage, dict):
        in_tok = usage.get("input_tokens")
        out_tok = usage.get("output_tokens")
        tot_tok = usage.get("total_tokens")
        if in_tok is not None or out_tok is not None or tot_tok is not None:
            in_val = int(in_tok) if in_tok is not None else 0
            out_val = int(out_tok) if out_tok is not None else 0
            tot_val = int(tot_tok) if tot_tok is not None else (in_val + out_val)
            return in_val, out_val, tot_val

    meta = getattr(response, "response_metadata", None)
    if isinstance(meta, dict):
        token_info = meta.get("token_usage") or meta.get("usage_metadata")
        if isinstance(token_info, dict):
            in_tok = token_info.get("prompt_tokens")
            if in_tok is None:
                in_tok = token_info.get("input_tokens")
            out_tok = token_info.get("completion_tokens")
            if out_tok is None:
                out_tok = token_info.get("output_tokens")
            tot_tok = token_info.get("total_tokens")
            if in_tok is not None or out_tok is not None or tot_tok is not None:
                in_val = int(in_tok) if in_tok is not None else 0
                out_val = int(out_tok) if out_tok is not None else 0
                tot_val = int(tot_tok) if tot_tok is not None else (in_val + out_val)
                return in_val, out_val, tot_val

    return None


def record_token_usage(
    response: Any,
    input_text: str,
    output_text: str,
    model: str,
    provider: str = "google",
) -> TokenUsageRecord:
    """
    Build a TokenUsageRecord preferring actual provider counts over local estimates.
    """
    actual = _extract_actual_counts(response)
    if actual is not None:
        in_val, out_val, tot_val = actual
        return TokenUsageRecord(
            model=model,
            provider=provider,
            input_tokens=in_val,
            output_tokens=out_val,
            total_tokens=tot_val,
            token_source="actual",
        )

    est_in = estimate_token_count(input_text)
    est_out = estimate_token_count(output_text)
    return TokenUsageRecord(
        model=model,
        provider=provider,
        input_tokens=est_in,
        output_tokens=est_out,
        total_tokens=est_in + est_out,
        token_source="estimated",
    )


def merge_token_records(*records: Optional[TokenUsageRecord]) -> Optional[TokenUsageRecord]:
    """Combine multiple TokenUsageRecords from the same request (e.g., chat rewrite + answer)."""
    valid = [r for r in records if r is not None]
    if not valid:
        return None

    in_sum = sum(r.input_tokens for r in valid)
    out_sum = sum(r.output_tokens for r in valid)
    tot_sum = sum(r.total_tokens for r in valid)
    source: TokenSource = (
        "actual" if all(r.token_source == "actual" for r in valid) else "estimated"
    )
    return TokenUsageRecord(
        model=valid[-1].model,
        provider=valid[-1].provider,
        input_tokens=in_sum,
        output_tokens=out_sum,
        total_tokens=tot_sum,
        token_source=source,
    )


def calculate_cost(
    token_record: TokenUsageRecord,
    settings: Optional[ObservabilitySettings] = None,
) -> CostRecord:
    """
    Calculate estimated USD cost from a TokenUsageRecord and configured model pricing.

    Returns `pricing_configured=False` with `None` cost values if rates are not configured.
    """
    pricing = resolve_model_pricing(
        model_name=token_record.model,
        provider=token_record.provider,
        settings=settings,
    )

    if not pricing.is_configured:
        return CostRecord(
            model=token_record.model,
            provider=pricing.provider,
            input_tokens=token_record.input_tokens,
            output_tokens=token_record.output_tokens,
            input_price_per_1m_tokens=pricing.input_price_per_1m_tokens,
            output_price_per_1m_tokens=pricing.output_price_per_1m_tokens,
            input_cost_usd=None,
            output_cost_usd=None,
            total_cost_usd=None,
            pricing_configured=False,
        )

    assert pricing.input_price_per_1m_tokens is not None
    assert pricing.output_price_per_1m_tokens is not None

    in_cost = (token_record.input_tokens / 1_000_000.0) * pricing.input_price_per_1m_tokens
    out_cost = (token_record.output_tokens / 1_000_000.0) * pricing.output_price_per_1m_tokens
    total_cost = in_cost + out_cost

    return CostRecord(
        model=token_record.model,
        provider=pricing.provider,
        input_tokens=token_record.input_tokens,
        output_tokens=token_record.output_tokens,
        input_price_per_1m_tokens=pricing.input_price_per_1m_tokens,
        output_price_per_1m_tokens=pricing.output_price_per_1m_tokens,
        input_cost_usd=round(in_cost, 8),
        output_cost_usd=round(out_cost, 8),
        total_cost_usd=round(total_cost, 8),
        pricing_configured=True,
    )
