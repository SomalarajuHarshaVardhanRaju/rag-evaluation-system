"""
Module 49: SQLAlchemy 2.0 Backend-Agnostic Telemetry Store (SQLite & PostgreSQL).

Keeps SQLite as the zero-setup local default while supporting PostgreSQL via
`TELEMETRY_DATABASE_URL` with connection pooling and transaction handling.
Includes an SQLite -> PostgreSQL/target migration helper.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Column,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    insert,
    select,
)
from sqlalchemy.engine import Engine

metadata = MetaData()

telemetry_requests = Table(
    "telemetry_requests",
    metadata,
    Column("request_id", String(128), primary_key=True),
    Column("tenant_id", String(128), nullable=True),
    Column("endpoint", String(128), nullable=False),
    Column("status_code", Integer, nullable=False),
    Column("total_latency_ms", Float, nullable=False),
    Column("model", String(128), nullable=True),
    Column("total_tokens", Integer, nullable=True),
    Column("total_cost_usd", Float, nullable=True),
    Column("timestamp_utc", String(64), nullable=False),
)

telemetry_audit_logs = Table(
    "telemetry_audit_logs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("actor", String(128), nullable=False),
    Column("tenant_id", String(128), nullable=False),
    Column("action", String(128), nullable=False),
    Column("outcome", String(32), nullable=False),
    Column("detail", Text, nullable=True),
    Column("timestamp_utc", String(64), nullable=False),
)


class TelemetryDatabase:
    """Pooled SQLAlchemy 2.0 store supporting both SQLite and PostgreSQL URLs."""

    def __init__(self, database_url: Optional[str] = None) -> None:
        self.database_url = (
            database_url
            or os.getenv("TELEMETRY_DATABASE_URL", "").strip()
            or "sqlite:///data/telemetry_sqlalchemy.db"
        )
        engine_kwargs: Dict[str, Any] = {"future": True}
        if self.database_url.startswith("postgresql"):
            engine_kwargs["pool_size"] = 5
            engine_kwargs["max_overflow"] = 10
            engine_kwargs["pool_pre_ping"] = True
        self.engine: Engine = create_engine(self.database_url, **engine_kwargs)
        metadata.create_all(self.engine)

    def record_request(self, record: Dict[str, Any]) -> None:
        row = {
            "request_id": record["request_id"],
            "tenant_id": record.get("tenant_id"),
            "endpoint": record["endpoint"],
            "status_code": int(record["status_code"]),
            "total_latency_ms": float(record["total_latency_ms"]),
            "model": record.get("model"),
            "total_tokens": record.get("total_tokens"),
            "total_cost_usd": record.get("total_cost_usd"),
            "timestamp_utc": record.get("timestamp_utc") or datetime.now(timezone.utc).isoformat(),
        }
        with self.engine.begin() as conn:
            conn.execute(insert(telemetry_requests), [row])

    def list_requests(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(telemetry_requests).limit(limit)).mappings().all()
        return [dict(r) for r in rows]


def migrate_sqlite_requests_to_target(sqlite_path: Path, target_db: TelemetryDatabase) -> int:
    """Copy request telemetry rows from legacy SQLite `requests` table to target SQLAlchemy DB."""
    if not sqlite_path.exists():
        return 0
    conn = sqlite3.connect(str(sqlite_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT request_id, endpoint, status_code, total_latency_ms, model, timestamp_utc FROM requests"
        ).fetchall()
    finally:
        conn.close()

    migrated = 0
    for row in rows:
        target_db.record_request(dict(row))
        migrated += 1
    return migrated
