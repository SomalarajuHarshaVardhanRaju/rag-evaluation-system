"""
Module 34: Advanced Memory System with Session & Tenant Isolation.

Provides:
- Short-term sliding-window conversation memory
- Long-term persistent SQLite memory with relevance scoring
- Conversation summarization & context compression
- TTL-based memory expiration & explicit deletion
- Strict (tenant_id, session_id) isolation — zero cross-user leakage
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.retriever import tokenize


def summarize_turns(messages: List[Dict[str, str]], max_chars: int = 500) -> str:
    """Compact conversation history into a concise summary string."""
    if not messages:
        return ""
    lines = [f"{m['role']}: {m['content'].strip()}" for m in messages]
    joined = " | ".join(lines)
    if len(joined) <= max_chars:
        return joined
    return joined[: max_chars - 3].rstrip() + "..."


class MemoryManager:
    """SQLite-backed short-term & long-term memory with strict tenant/session isolation."""

    def __init__(self, db_path: Path, retention_days: int = 30) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.retention_days = retention_days
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memory_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    memory_type TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL,
                    expires_at_utc TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mem_scope
                    ON memory_entries(tenant_id, session_id, memory_type);
                CREATE INDEX IF NOT EXISTS idx_mem_expires
                    ON memory_entries(expires_at_utc);
                """
            )

    def add_message(
        self,
        *,
        tenant_id: str,
        session_id: str,
        role: str,
        content: str,
        memory_type: str = "short_term",
        ttl_hours: Optional[int] = None,
    ) -> int:
        now = datetime.now(timezone.utc)
        expires = now + (timedelta(hours=ttl_hours) if ttl_hours is not None else timedelta(days=self.retention_days))
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO memory_entries (
                    tenant_id, session_id, memory_type, role, content, created_at_utc, expires_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (tenant_id, session_id, memory_type, role, content, now.isoformat(), expires.isoformat()),
            )
            return int(cur.lastrowid)

    def get_short_term(
        self,
        *,
        tenant_id: str,
        session_id: str,
        limit: int = 8,
    ) -> List[Dict[str, str]]:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT role, content, created_at_utc
                FROM memory_entries
                WHERE tenant_id = ? AND session_id = ? AND memory_type = 'short_term'
                  AND expires_at_utc > ?
                ORDER BY id DESC LIMIT ?
                """,
                (tenant_id, session_id, now_iso, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def retrieve_relevant_memories(
        self,
        *,
        tenant_id: str,
        session_id: str,
        query: str,
        top_k: int = 3,
    ) -> List[Dict[str, Any]]:
        """Score stored memories inside the exact (tenant_id, session_id) scope."""
        q_tokens = set(tokenize(query, remove_stopwords=True))
        if not q_tokens:
            return []
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, role, content, memory_type, created_at_utc
                FROM memory_entries
                WHERE tenant_id = ? AND session_id = ? AND expires_at_utc > ?
                """,
                (tenant_id, session_id, now_iso),
            ).fetchall()

        scored: List[Dict[str, Any]] = []
        for row in rows:
            m_tokens = set(tokenize(row["content"], remove_stopwords=True))
            if not m_tokens:
                continue
            overlap = len(q_tokens & m_tokens) / len(q_tokens)
            if overlap > 0:
                scored.append({**dict(row), "relevance_score": round(overlap, 4)})
        scored.sort(key=lambda item: item["relevance_score"], reverse=True)
        return scored[:top_k]

    def compress_and_summarize(self, *, tenant_id: str, session_id: str, max_chars: int = 400) -> str:
        turns = self.get_short_term(tenant_id=tenant_id, session_id=session_id, limit=50)
        summary = summarize_turns(turns, max_chars=max_chars)
        if summary:
            self.add_message(
                tenant_id=tenant_id,
                session_id=session_id,
                role="system",
                content=summary,
                memory_type="long_term",
            )
        return summary

    def purge_expired(self) -> int:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memory_entries WHERE expires_at_utc <= ?", (now_iso,))
        return cur.rowcount

    def delete_session(self, *, tenant_id: str, session_id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM memory_entries WHERE tenant_id = ? AND session_id = ?",
                (tenant_id, session_id),
            )
        return cur.rowcount
