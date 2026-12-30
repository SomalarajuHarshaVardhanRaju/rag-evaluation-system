"""
Module 18 (Phase 2): API Key Authentication with Constant-Time Comparison.

Reads valid API keys strictly from environment variables (no hardcoded secrets):
- RAG_API_KEY  : single API key
- RAG_API_KEYS : optional comma-separated list of valid API keys (for rotation)

Accepts client credentials via either:
- `X-API-Key: <key>`
- `Authorization: Bearer <key>`
"""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import List, Optional

from fastapi import Header, HTTPException, status


def get_configured_api_keys() -> List[str]:
    """Load configured API keys from RAG_API_KEY and/or RAG_API_KEYS."""
    keys: List[str] = []

    single_key = os.getenv("RAG_API_KEY", "").strip()
    if single_key:
        keys.append(single_key)

    multi_keys = os.getenv("RAG_API_KEYS", "")
    for item in multi_keys.split(","):
        cleaned = item.strip()
        if cleaned and cleaned not in keys:
            keys.append(cleaned)

    return keys


def is_auth_configured() -> bool:
    """Return True if at least one valid API key is configured in the environment."""
    return len(get_configured_api_keys()) > 0


def extract_api_key(
    x_api_key: Optional[str] = None,
    authorization: Optional[str] = None,
) -> Optional[str]:
    """Extract an API key from X-API-Key or Authorization Bearer header."""
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()

    if authorization and authorization.strip():
        parts = authorization.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()

    return None


def verify_api_key_value(provided_key: str, valid_keys: List[str]) -> bool:
    """
    Compare `provided_key` against all configured keys using constant-time comparison.

    Evaluates every configured key without short-circuiting so timing does not
    leak which key index matched.
    """
    if not provided_key or not valid_keys:
        return False

    matched = False
    for expected_key in valid_keys:
        if hmac.compare_digest(provided_key, expected_key):
            matched = True
    return matched


def hash_api_key_for_identity(api_key: str) -> str:
    """Derive a non-reversible short identifier for rate limiting (never stores raw key)."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]


async def require_api_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> str:
    """
    FastAPI dependency enforcing API key authentication on protected routes.

    Returns a hashed client identity (safe for rate limiting and logging).
    Raises:
        HTTPException 503 if server API keys are not configured.
        HTTPException 401 if key is missing or invalid.
    """
    valid_keys = get_configured_api_keys()
    if not valid_keys:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="API authentication is not configured on the server. Set RAG_API_KEY in .env.",
        )

    provided_key = extract_api_key(x_api_key=x_api_key, authorization=authorization)
    if not provided_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key. Provide 'X-API-Key' or 'Authorization: Bearer <key>'.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not verify_api_key_value(provided_key, valid_keys):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return hash_api_key_for_identity(provided_key)
