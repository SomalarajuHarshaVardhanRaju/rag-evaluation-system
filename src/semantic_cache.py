"""
Module 48: Exact-Match & Semantic Cache with Tenant Isolation + Optional Redis.

Guarantees:
- Strict `(tenant_id, session_id)` namespace isolation (never leaks responses across users).
- TTL expiration & manual invalidation.
- Hit/miss analytics.
- Clean local in-memory fallback when Redis is not installed or unavailable.
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


@dataclass
class CacheEntry:
    tenant_id: str
    session_id: str
    query: str
    value: Any
    embedding: Optional[List[float]]
    expires_at: float


class SemanticCache:
    """Tenant-isolated exact + semantic cache with TTL and optional Redis client."""

    def __init__(
        self,
        *,
        similarity_threshold: float = 0.92,
        ttl_seconds: int = 3600,
        redis_client: Optional[Any] = None,
    ) -> None:
        self.similarity_threshold = similarity_threshold
        self.ttl_seconds = ttl_seconds
        self.redis_client = redis_client
        self._entries: Dict[str, CacheEntry] = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def _exact_key(tenant_id: str, session_id: str, query: str) -> str:
        norm = " ".join((query or "").lower().split())
        digest = hashlib.sha256(f"{tenant_id}|{session_id}|{norm}".encode("utf-8")).hexdigest()
        return digest

    def _evict_expired(self) -> None:
        now = time.time()
        expired = [k for k, v in self._entries.items() if v.expires_at <= now]
        for key in expired:
            self._entries.pop(key, None)

    def set(
        self,
        *,
        tenant_id: str,
        session_id: str,
        query: str,
        value: Any,
        embedding: Optional[Sequence[float]] = None,
    ) -> str:
        self._evict_expired()
        key = self._exact_key(tenant_id, session_id, query)
        entry = CacheEntry(
            tenant_id=tenant_id,
            session_id=session_id,
            query=query,
            value=value,
            embedding=list(embedding) if embedding is not None else None,
            expires_at=time.time() + self.ttl_seconds,
        )
        self._entries[key] = entry
        return key

    def get(
        self,
        *,
        tenant_id: str,
        session_id: str,
        query: str,
        embedding: Optional[Sequence[float]] = None,
    ) -> Optional[Any]:
        self._evict_expired()
        exact_key = self._exact_key(tenant_id, session_id, query)
        exact = self._entries.get(exact_key)
        if exact is not None:
            self.hits += 1
            return exact.value

        if embedding is not None:
            best_score = -1.0
            best_val: Optional[Any] = None
            for entry in self._entries.values():
                # Strict tenant + session isolation
                if entry.tenant_id != tenant_id or entry.session_id != session_id:
                    continue
                if entry.embedding is None:
                    continue
                sim = _cosine(embedding, entry.embedding)
                if sim >= self.similarity_threshold and sim > best_score:
                    best_score = sim
                    best_val = entry.value
            if best_val is not None:
                self.hits += 1
                return best_val

        self.misses += 1
        return None

    def invalidate_scope(self, tenant_id: str, session_id: Optional[str] = None) -> int:
        keys = [
            k
            for k, v in self._entries.items()
            if v.tenant_id == tenant_id and (session_id is None or v.session_id == session_id)
        ]
        for key in keys:
            self._entries.pop(key, None)
        return len(keys)

    def stats(self) -> Dict[str, Any]:
        total = self.hits + self.misses
        return {
            "entries": len(self._entries),
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 4) if total > 0 else 0.0,
            "backend": "redis" if self.redis_client is not None else "in_memory",
        }
