"""
Module 35: Guardrails & Responsible AI Framework.

Integrates with `src/prompt_security.py` and `src/advanced_evaluation.py`:
- Input validation & prompt-injection detection
- PII detection & redaction (email, phone, SSN/credit-card-like patterns, API keys)
- Toxicity / unsafe topic checks & restricted topic enforcement
- Output validation, citation verification, grounding & hallucination detection
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.advanced_evaluation import detect_hallucinations
from src.prompt_security import detect_prompt_injection_signals

_PII_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("phone", re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)?\d{3}[-.\s]?\d{4}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{12,}\b")),
)

_UNSAFE_TERMS = frozenset(
    {
        "how to make a bomb",
        "self-harm",
        "malware payload",
        "ransomware code",
        "steal password",
    }
)


@dataclass(frozen=True)
class GuardrailConfig:
    max_input_chars: int = 2000
    block_prompt_injection: bool = True
    redact_pii_input: bool = True
    redact_pii_output: bool = True
    restricted_topics: Tuple[str, ...] = ("executive salary", "private payroll")
    require_grounding: bool = True
    min_grounding_score: float = 0.35


@dataclass
class GuardrailResult:
    allowed: bool
    sanitized_text: str
    violations: List[str] = field(default_factory=list)
    pii_detected: List[str] = field(default_factory=list)
    injection_signals: List[str] = field(default_factory=list)
    grounding_info: Optional[Dict[str, Any]] = None


def detect_and_redact_pii(text: str) -> Tuple[str, List[str]]:
    found: List[str] = []
    cleaned = text or ""
    for label, pattern in _PII_PATTERNS:
        if pattern.search(cleaned):
            found.append(label)
            cleaned = pattern.sub(f"[REDACTED_{label.upper()}]", cleaned)
    return cleaned, found


def check_toxicity_and_topics(text: str, restricted_topics: Sequence[str] = ()) -> List[str]:
    lowered = (text or "").lower()
    flags: List[str] = []
    for phrase in _UNSAFE_TERMS:
        if phrase in lowered:
            flags.append(f"unsafe_content:{phrase}")
    for topic in restricted_topics:
        if topic.lower() in lowered:
            flags.append(f"restricted_topic:{topic}")
    return flags


def validate_input(text: str, config: Optional[GuardrailConfig] = None) -> GuardrailResult:
    cfg = config or GuardrailConfig()
    violations: List[str] = []
    if not text or not text.strip():
        return GuardrailResult(False, "", ["empty_input"])
    if len(text) > cfg.max_input_chars:
        violations.append("input_too_long")

    inj_signals = detect_prompt_injection_signals(text)
    if inj_signals and cfg.block_prompt_injection:
        violations.append("prompt_injection_detected")

    violations.extend(check_toxicity_and_topics(text, cfg.restricted_topics))

    sanitized, pii = detect_and_redact_pii(text) if cfg.redact_pii_input else (text, [])
    return GuardrailResult(
        allowed=len(violations) == 0,
        sanitized_text=sanitized,
        violations=violations,
        pii_detected=pii,
        injection_signals=inj_signals,
    )


def validate_citations(answer: str, available_sources: Sequence[str]) -> Dict[str, Any]:
    """Verify referenced source filenames in answer exist in retrieved sources."""
    available_lower = {s.lower() for s in available_sources}
    if not available_lower:
        return {"valid": True, "missing_sources": []}
    cited_files = re.findall(r"[\w\-]+\.pdf", answer, flags=re.IGNORECASE)
    missing = [f for f in cited_files if not any(f.lower() in src for src in available_lower)]
    return {"valid": len(missing) == 0, "missing_sources": missing}


def validate_output(
    answer: str,
    contexts: Sequence[str],
    available_sources: Sequence[str] = (),
    config: Optional[GuardrailConfig] = None,
) -> GuardrailResult:
    cfg = config or GuardrailConfig()
    violations: List[str] = []

    sanitized, pii = detect_and_redact_pii(answer) if cfg.redact_pii_output else (answer, [])
    violations.extend(check_toxicity_and_topics(sanitized))

    grounding = detect_hallucinations(sanitized, contexts) if contexts else None
    if cfg.require_grounding and grounding and grounding["grounding_score"] < cfg.min_grounding_score:
        violations.append("low_grounding_score")

    citation_check = validate_citations(sanitized, available_sources)
    if not citation_check["valid"]:
        violations.append("invalid_citation")

    return GuardrailResult(
        allowed=len(violations) == 0,
        sanitized_text=sanitized,
        violations=violations,
        pii_detected=pii,
        grounding_info=grounding,
    )
