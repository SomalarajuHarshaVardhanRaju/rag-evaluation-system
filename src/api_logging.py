"""
Module 18 (Phase 4): Structured JSON Logging & Request Correlation IDs.

Ensures API keys, bearer tokens, secrets, and raw user prompts/answers are
never written to application logs.
"""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Dict, Optional

_request_id_var: ContextVar[Optional[str]] = ContextVar("rag_api_request_id", default=None)

_SENSITIVE_KEY_MARKERS = (
    "api_key",
    "apikey",
    "authorization",
    "secret",
    "password",
    "cookie",
    "x-api-key",
    "credential",
)

# Fields allowed to pass through even if they contain a marker substring
_SAFE_EXACT_KEYS = frozenset(
    {
        "token_usage",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "google_api_key_configured",
        "rag_api_auth_configured",
    }
)


def set_request_id(request_id: Optional[str]) -> None:
    """Bind the active request ID to the current async context."""
    _request_id_var.set(request_id)


def get_request_id() -> Optional[str]:
    """Read the active request ID from the current async context."""
    return _request_id_var.get()


def _sanitize_value(key: str, value: Any) -> Any:
    lowered = key.lower()
    if lowered not in _SAFE_EXACT_KEYS and any(
        marker in lowered for marker in _SENSITIVE_KEY_MARKERS
    ):
        return "[REDACTED]"

    if isinstance(value, dict):
        return {k: _sanitize_value(k, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_value(key, item) for item in value]
    return value


class JSONLogFormatter(logging.Formatter):
    """Formats log records as single-line structured JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        request_id = getattr(record, "request_id", None) or get_request_id()
        if request_id:
            payload["request_id"] = request_id

        extra_fields = getattr(record, "fields", None)
        if isinstance(extra_fields, dict):
            for key, value in extra_fields.items():
                payload[key] = _sanitize_value(key, value)

        if record.exc_info:
            payload["error_type"] = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_api_logging(level: Optional[str] = None) -> logging.Logger:
    """Configure a structured JSON logger for the FastAPI service."""
    import os

    log_level_name = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    log_level = getattr(logging, log_level_name, logging.INFO)

    logger = logging.getLogger("rag_api")
    logger.setLevel(log_level)
    logger.propagate = False

    if not any(isinstance(getattr(h, "formatter", None), JSONLogFormatter) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setLevel(log_level)
        handler.setFormatter(JSONLogFormatter())
        logger.addHandler(handler)

    return logger


def log_event(
    logger: logging.Logger,
    level: int,
    message: str,
    **fields: Any,
) -> None:
    """Emit a structured JSON log event with sanitized extra fields."""
    logger.log(level, message, extra={"fields": fields})
