"""
Module 45: Automated Prompt Registry, Versioning & Optimization Framework.

Tracks prompt versions, runs evaluation comparisons, suggests improvements,
and supports explicit rollback. Never auto-promotes a prompt without validation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional


@dataclass
class PromptVersion:
    name: str
    version: int
    template: str
    score: Optional[float] = None
    active: bool = False
    notes: str = ""
    created_at_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class PromptRegistry:
    """Versioned prompt registry with safe validation-gated promotion & rollback."""

    def __init__(self) -> None:
        self._versions: Dict[str, List[PromptVersion]] = {}

    def register(self, name: str, template: str, *, notes: str = "", activate: bool = False) -> PromptVersion:
        bucket = self._versions.setdefault(name, [])
        next_ver = len(bucket) + 1
        pv = PromptVersion(name=name, version=next_ver, template=template, notes=notes, active=False)
        if activate or not bucket:
            for item in bucket:
                item.active = False
            pv.active = True
        bucket.append(pv)
        return pv

    def record_score(self, name: str, version: int, score: float) -> PromptVersion:
        pv = self.get(name, version)
        pv.score = round(float(score), 4)
        return pv

    def get(self, name: str, version: int) -> PromptVersion:
        for pv in self._versions.get(name, []):
            if pv.version == version:
                return pv
        raise KeyError(f"Prompt '{name}' v{version} not found.")

    def get_active(self, name: str) -> PromptVersion:
        for pv in self._versions.get(name, []):
            if pv.active:
                return pv
        raise KeyError(f"No active prompt found for '{name}'.")

    def promote(self, name: str, version: int, *, min_score: float = 0.85) -> PromptVersion:
        candidate = self.get(name, version)
        if candidate.score is None or candidate.score < min_score:
            raise ValueError(
                f"Cannot promote '{name}' v{version}: validated score must be >= {min_score:.2f} "
                f"(got {candidate.score})."
            )
        for pv in self._versions[name]:
            pv.active = pv.version == version
        return candidate

    def rollback(self, name: str, target_version: int) -> PromptVersion:
        target = self.get(name, target_version)
        for pv in self._versions[name]:
            pv.active = pv.version == target_version
        return target

    def suggest_improvements(self, metrics: Dict[str, float]) -> List[str]:
        suggestions: List[str] = []
        if metrics.get("faithfulness", 1.0) < 0.90:
            suggestions.append("Add explicit instruction to quote only facts inside <retrieved_documents> and refuse guessing.")
        if metrics.get("answer_relevancy", 1.0) < 0.85:
            suggestions.append("Instruct the model to answer the exact question first in one concise sentence.")
        if metrics.get("answer_correctness", 1.0) < 0.85:
            suggestions.append("Include key policy conditions/exceptions in the answer without truncating required details.")
        if not suggestions:
            suggestions.append("Current prompt meets all target metrics.")
        return suggestions
