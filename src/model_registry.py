"""
Module 36: LLM Model Registry, Benchmarking & LoRA/PEFT Fine-Tuning Prep.

Supports offline model comparison, dataset preparation (JSONL SFT format),
and declarative LoRA/PEFT config generation without executing GPU training.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence


@dataclass
class ModelEntry:
    model_id: str
    provider: str
    tier: str  # "fast" | "balanced" | "reasoning" | "fine_tuned"
    max_context_tokens: int
    tags: List[str] = field(default_factory=list)


class ModelRegistry:
    """In-memory / JSON-exportable registry of candidate LLM models."""

    def __init__(self) -> None:
        self._models: Dict[str, ModelEntry] = {}

    def register(self, entry: ModelEntry) -> None:
        self._models[entry.model_id] = entry

    def get(self, model_id: str) -> Optional[ModelEntry]:
        return self._models.get(model_id)

    def list_models(self, tier: Optional[str] = None) -> List[ModelEntry]:
        models = list(self._models.values())
        return [m for m in models if m.tier == tier] if tier else models


def create_default_model_registry() -> ModelRegistry:
    reg = ModelRegistry()
    reg.register(ModelEntry("gemini-3.5-flash-lite", "google", "fast", 1_000_000, ["default", "low-latency"]))
    reg.register(ModelEntry("gemini-2.5-flash", "google", "balanced", 1_000_000, ["general"]))
    reg.register(ModelEntry("gemini-2.5-pro", "google", "reasoning", 2_000_000, ["complex-reasoning"]))
    return reg


def compare_model_benchmarks(results: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Rank models across quality (weight 0.6), latency (0.2), and token efficiency (0.2).
    Input rows: {model_id, quality_score, avg_latency_ms, avg_tokens}
    """
    if not results:
        return {"best_model": None, "ranked": []}

    max_lat = max(float(r.get("avg_latency_ms", 1.0)) for r in results) or 1.0
    max_tok = max(float(r.get("avg_tokens", 1.0)) for r in results) or 1.0

    ranked: List[Dict[str, Any]] = []
    for row in results:
        q = float(row.get("quality_score", 0.0))
        lat_norm = 1.0 - (float(row.get("avg_latency_ms", max_lat)) / max_lat)
        tok_norm = 1.0 - (float(row.get("avg_tokens", max_tok)) / max_tok)
        score = round(0.6 * q + 0.2 * lat_norm + 0.2 * tok_norm, 4)
        ranked.append({**row, "composite_score": score})

    ranked.sort(key=lambda r: r["composite_score"], reverse=True)
    return {"best_model": ranked[0]["model_id"], "ranked": ranked}


def prepare_sft_dataset(
    eval_cases: Sequence[Dict[str, Any]],
    output_path: Path,
) -> Dict[str, Any]:
    """Format Q&A benchmark cases into instruction-tuning JSONL (no GPU required)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with output_path.open("w", encoding="utf-8") as handle:
        for case in eval_cases:
            context = "\n".join(case.get("expected_contexts") or case.get("contexts") or [])
            record = {
                "instruction": "Answer strictly using the provided policy context.",
                "input": f"Context:\n{context}\n\nQuestion:\n{case['question']}",
                "output": case["ground_truth"],
            }
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            written += 1
    return {"output_path": str(output_path), "examples_written": written}


def build_lora_config(
    base_model: str,
    *,
    lora_r: int = 16,
    lora_alpha: int = 32,
    lora_dropout: float = 0.05,
    epochs: int = 3,
    learning_rate: float = 2e-4,
) -> Dict[str, Any]:
    """Generate a declarative LoRA/PEFT training configuration (dry-run prep only)."""
    return {
        "base_model": base_model,
        "method": "LoRA/PEFT",
        "lora_r": lora_r,
        "lora_alpha": lora_alpha,
        "lora_dropout": lora_dropout,
        "target_modules": ["q_proj", "v_proj"],
        "epochs": epochs,
        "learning_rate": learning_rate,
        "execute_automatically": False,
    }
