"""
Module 19: Centralized Observability & Pricing Configuration Loader.

Reads settings dynamically from environment variables (no hardcoded secrets)
and loads model pricing from `config/pricing.json`.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "observability.db"
DEFAULT_PRICING_PATH = PROJECT_ROOT / "config" / "pricing.json"


def _parse_bool(value: Optional[str], default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _parse_optional_float(value: Optional[str]) -> Optional[float]:
    if value is None or value.strip() == "":
        return None
    try:
        parsed = float(value.strip())
    except ValueError:
        return None
    return parsed if parsed >= 0.0 else None


@dataclass(frozen=True)
class ModelPricing:
    """Configured price rates per 1M tokens (USD) for a single model."""

    model: str
    provider: str
    input_price_per_1m_tokens: Optional[float]
    output_price_per_1m_tokens: Optional[float]

    @property
    def is_configured(self) -> bool:
        return (
            self.input_price_per_1m_tokens is not None
            and self.output_price_per_1m_tokens is not None
        )


@dataclass(frozen=True)
class ObservabilitySettings:
    """Runtime observability settings read from environment variables."""

    observability_enabled: bool
    db_path: Path
    otel_enabled: bool
    otel_service_name: str
    prometheus_enabled: bool
    pricing_config_path: Path
    gemini_input_price_override: Optional[float]
    gemini_output_price_override: Optional[float]
    azure_monitor_enabled: bool = False
    applicationinsights_connection_string: Optional[str] = None
    otel_sampling_ratio: float = 1.0


def get_observability_settings() -> ObservabilitySettings:
    """Read current observability settings from environment variables."""
    db_raw = os.getenv("OBSERVABILITY_DB_PATH", "").strip()
    db_path = Path(db_raw) if db_raw else DEFAULT_DB_PATH
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path

    pricing_raw = os.getenv("PRICING_CONFIG_PATH", "").strip()
    pricing_path = Path(pricing_raw) if pricing_raw else DEFAULT_PRICING_PATH
    if not pricing_path.is_absolute():
        pricing_path = PROJECT_ROOT / pricing_path

    app_insights_conn = os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "").strip() or None
    raw_ratio = _parse_optional_float(os.getenv("OTEL_SAMPLING_RATIO"))
    sampling_ratio = min(1.0, max(0.0, raw_ratio)) if raw_ratio is not None else 1.0

    return ObservabilitySettings(
        observability_enabled=_parse_bool(os.getenv("OBSERVABILITY_ENABLED"), True),
        db_path=db_path,
        otel_enabled=_parse_bool(os.getenv("OTEL_ENABLED"), True),
        otel_service_name=os.getenv("OTEL_SERVICE_NAME", "rag-evaluation-api").strip()
        or "rag-evaluation-api",
        prometheus_enabled=_parse_bool(os.getenv("PROMETHEUS_ENABLED"), True),
        pricing_config_path=pricing_path,
        gemini_input_price_override=_parse_optional_float(
            os.getenv("GEMINI_INPUT_PRICE_PER_1M_TOKENS")
        ),
        gemini_output_price_override=_parse_optional_float(
            os.getenv("GEMINI_OUTPUT_PRICE_PER_1M_TOKENS")
        ),
        azure_monitor_enabled=_parse_bool(
            os.getenv("AZURE_MONITOR_ENABLED"),
            default=bool(app_insights_conn),
        ),
        applicationinsights_connection_string=app_insights_conn,
        otel_sampling_ratio=sampling_ratio,
    )


def load_pricing_catalog(pricing_path: Optional[Path] = None) -> Dict[str, ModelPricing]:
    """Load per-model pricing rates from the JSON configuration file."""
    path = pricing_path or get_observability_settings().pricing_config_path
    if not path.exists():
        return {}

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    models = raw.get("models")
    if not isinstance(models, dict):
        return {}

    catalog: Dict[str, ModelPricing] = {}
    for model_name, entry in models.items():
        if not isinstance(entry, dict):
            continue
        in_rate = entry.get("input_price_per_1m_tokens")
        out_rate = entry.get("output_price_per_1m_tokens")
        catalog[model_name] = ModelPricing(
            model=model_name,
            provider=str(entry.get("provider", "google")),
            input_price_per_1m_tokens=float(in_rate)
            if isinstance(in_rate, (int, float)) and in_rate >= 0
            else None,
            output_price_per_1m_tokens=float(out_rate)
            if isinstance(out_rate, (int, float)) and out_rate >= 0
            else None,
        )
    return catalog


def resolve_model_pricing(
    model_name: str,
    provider: str = "google",
    settings: Optional[ObservabilitySettings] = None,
) -> ModelPricing:
    """
    Resolve pricing for `model_name`.

    Precedence:
    1. Environment overrides (`GEMINI_INPUT_PRICE_PER_1M_TOKENS`,
       `GEMINI_OUTPUT_PRICE_PER_1M_TOKENS`) for Gemini/Google models.
    2. `config/pricing.json` entry for `model_name`.
    3. Unconfigured (`None` rates) so costs are never silently fabricated.
    """
    cfg = settings or get_observability_settings()
    catalog = load_pricing_catalog(cfg.pricing_config_path)
    existing = catalog.get(model_name)

    in_rate = existing.input_price_per_1m_tokens if existing else None
    out_rate = existing.output_price_per_1m_tokens if existing else None
    resolved_provider = existing.provider if existing else provider

    if resolved_provider.lower() in ("google", "gemini"):
        if cfg.gemini_input_price_override is not None:
            in_rate = cfg.gemini_input_price_override
        if cfg.gemini_output_price_override is not None:
            out_rate = cfg.gemini_output_price_override

    return ModelPricing(
        model=model_name,
        provider=resolved_provider,
        input_price_per_1m_tokens=in_rate,
        output_price_per_1m_tokens=out_rate,
    )
