"""
Module 44: Secure Read-Only Text-to-SQL Agent.

Safety Guarantees:
- Strictly allows single-statement read-only SELECT / WITH queries only.
- Blocks DROP, DELETE, UPDATE, INSERT, ALTER, CREATE, PRAGMA, ATTACH, DETACH,
  EXEC, GRANT, REVOKE, and comment-based injection tricks.
- Executes SQLite in immutable read-only URI mode (`mode=ro`) with timeout.
- Records audit log entries without exposing credentials.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_FORBIDDEN_SQL_RE = re.compile(
    r"\b(DROP|DELETE|UPDATE|INSERT|ALTER|CREATE|REPLACE|TRUNCATE|PRAGMA|ATTACH|DETACH|VACUUM|REINDEX|GRANT|REVOKE|EXEC|EXECUTE)\b",
    re.IGNORECASE,
)


@dataclass
class SQLAuditEntry:
    sql: str
    status: str
    row_count: int
    duration_ms: float
    error: Optional[str] = None


def validate_safe_select_sql(sql: str) -> str:
    cleaned = (sql or "").strip()
    if not cleaned:
        raise ValueError("SQL query cannot be empty.")
    # Reject SQL comments used to hide destructive statements
    if "--" in cleaned or "/*" in cleaned or "*/" in cleaned:
        raise ValueError("SQL comments are not allowed.")
    # Allow at most one trailing semicolon
    without_trailing = cleaned.rstrip(";").strip()
    if ";" in without_trailing:
        raise ValueError("Multiple SQL statements are not allowed.")
    if not re.match(r"^(SELECT|WITH)\b", without_trailing, flags=re.IGNORECASE):
        raise ValueError("Only read-only SELECT or WITH queries are allowed.")
    match = _FORBIDDEN_SQL_RE.search(without_trailing)
    if match:
        raise ValueError(f"Forbidden SQL keyword detected: {match.group(1).upper()}")
    return without_trailing


def discover_sqlite_schema(db_path: Path) -> Dict[str, List[Dict[str, str]]]:
    uri = f"file:{Path(db_path).resolve().as_posix()}?mode=ro"
    schema: Dict[str, List[Dict[str, str]]] = {}
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    try:
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for (table_name,) in tables:
            cols = conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()
            schema[table_name] = [{"name": col[1], "type": col[2]} for col in cols]
    finally:
        conn.close()
    return schema


class TextToSQLAgent:
    """Read-only SQLite Text-to-SQL engine with safety validation & audit logging."""

    def __init__(self, db_path: Path, max_rows: int = 100, timeout_seconds: float = 5.0) -> None:
        self.db_path = Path(db_path)
        self.max_rows = max_rows
        self.timeout_seconds = timeout_seconds
        self.audit_log: List[SQLAuditEntry] = []

    def execute_safe(
        self,
        sql: str,
        params: Optional[Sequence[Any]] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            safe_sql = validate_safe_select_sql(sql)
            uri = f"file:{self.db_path.resolve().as_posix()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=self.timeout_seconds)
            conn.row_factory = sqlite3.Row
            try:
                cur = conn.execute(safe_sql, tuple(params or ()))
                rows = [dict(r) for r in cur.fetchmany(self.max_rows)]
            finally:
                conn.close()
            dur = round((time.perf_counter() - t0) * 1000.0, 2)
            self.audit_log.append(SQLAuditEntry(safe_sql, "OK", len(rows), dur))
            return {
                "sql": safe_sql,
                "row_count": len(rows),
                "rows": rows,
                "duration_ms": dur,
                "summary": f"Returned {len(rows)} row(s) safely in read-only mode.",
            }
        except Exception as exc:
            dur = round((time.perf_counter() - t0) * 1000.0, 2)
            self.audit_log.append(SQLAuditEntry(sql[:200], "BLOCKED_OR_ERROR", 0, dur, str(exc)))
            raise

    def ask(
        self,
        question: str,
        *,
        generator_fn: Callable[[str, Dict[str, List[Dict[str, str]]]], Tuple[str, Sequence[Any]]],
    ) -> Dict[str, Any]:
        schema = discover_sqlite_schema(self.db_path)
        sql, params = generator_fn(question, schema)
        result = self.execute_safe(sql, params=params)
        return {"question": question, "schema_tables": sorted(schema.keys()), **result}
