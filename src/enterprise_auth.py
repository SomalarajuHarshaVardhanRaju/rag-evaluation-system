"""
Module 38: Enterprise JWT Authentication, RBAC, Tenant Isolation & Audit Logging.

Uses RFC-7519 HS256 JWT implemented with Python stdlib (`hmac`, `hashlib`, `base64`)
so zero extra packages are required and no secrets are hardcoded.
Includes Entra ID (Azure AD) issuer/audience configuration prep.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set

ROLE_PERMISSIONS: Dict[str, Set[str]] = {
    "admin": {"read", "query", "chat", "ingest", "evaluate", "manage_users", "view_audit"},
    "user": {"read", "query", "chat", "evaluate"},
    "readonly": {"read"},
}


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _get_jwt_secret(explicit_secret: Optional[str] = None) -> str:
    secret = (explicit_secret if explicit_secret is not None else os.getenv("JWT_SECRET_KEY", "")).strip()
    if not secret:
        raise ValueError("JWT_SECRET_KEY is not configured. Set it in .env or pass explicitly.")
    return secret


def create_access_token(
    *,
    subject: str,
    role: str,
    tenant_id: str,
    expires_in_seconds: int = 3600,
    secret_key: Optional[str] = None,
    issuer: str = "rag-evaluation-system",
) -> str:
    """Mint a signed HS256 JWT containing sub, role, tenant_id, iat, exp, iss."""
    if role not in ROLE_PERMISSIONS:
        raise ValueError(f"Unsupported role '{role}'. Valid: {sorted(ROLE_PERMISSIONS)}")
    secret = _get_jwt_secret(secret_key)
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": subject,
        "role": role,
        "tenant_id": tenant_id,
        "iss": issuer,
        "iat": now,
        "exp": now + int(expires_in_seconds),
    }
    signing_input = f"{_b64url_encode(json.dumps(header, separators=(',', ':')).encode())}.{_b64url_encode(json.dumps(payload, separators=(',', ':')).encode())}"
    signature = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url_encode(signature)}"


def verify_access_token(
    token: str,
    *,
    secret_key: Optional[str] = None,
    expected_issuer: Optional[str] = "rag-evaluation-system",
) -> Dict[str, Any]:
    """Validate HS256 signature (constant-time), expiration, and optional issuer."""
    secret = _get_jwt_secret(secret_key)
    parts = (token or "").split(".")
    if len(parts) != 3:
        raise ValueError("Malformed JWT token.")

    signing_input = f"{parts[0]}.{parts[1]}"
    expected_sig = _b64url_encode(
        hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(parts[2], expected_sig):
        raise ValueError("Invalid JWT signature.")

    payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
    if int(payload.get("exp", 0)) < int(time.time()):
        raise ValueError("JWT token has expired.")
    if expected_issuer and payload.get("iss") != expected_issuer:
        raise ValueError("Invalid JWT issuer.")
    return payload


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, set())


def enforce_tenant_access(actor_tenant_id: str, resource_tenant_id: str) -> None:
    if not actor_tenant_id or actor_tenant_id != resource_tenant_id:
        raise PermissionError("Cross-tenant access denied.")


def get_entra_id_config() -> Dict[str, Optional[str]]:
    """Return Azure Entra ID integration settings (prepared for enterprise SSO)."""
    tenant = os.getenv("ENTRA_TENANT_ID", "").strip() or None
    client_id = os.getenv("ENTRA_CLIENT_ID", "").strip() or None
    jwks_url = (
        f"https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys"
        if tenant
        else None
    )
    return {
        "tenant_id": tenant,
        "client_id": client_id,
        "issuer": f"https://login.microsoftonline.com/{tenant}/v2.0" if tenant else None,
        "jwks_url": jwks_url,
    }


@dataclass
class AuthAuditEvent:
    subject: str
    tenant_id: str
    action: str
    outcome: str
    timestamp: int


class AuthAuditLogger:
    """Append-only in-memory auth audit trail (safe for local dev & tests)."""

    def __init__(self) -> None:
        self.events: List[AuthAuditEvent] = []

    def record(self, subject: str, tenant_id: str, action: str, outcome: str) -> None:
        self.events.append(AuthAuditEvent(subject, tenant_id, action, outcome, int(time.time())))
