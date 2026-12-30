"""
Module 19: Persistent SQLite Observability, Tracing & Cost Analytics Store.

Stores structured metadata ONLY — never raw API keys, raw user prompts,
answers, or full document contents.
"""

from __future__ import annotations

import math
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.cost_analytics import CostRecord, TokenUsageRecord
from src.observability_config import get_observability_settings


def _percentile(sorted_values: Sequence[float], pct: float) -> Optional[float]:
    """Compute a linear-interpolated percentile on an ascending sequence."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(float(sorted_values[0]), 2)
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return round(float(sorted_values[lower]), 2)
    weight = rank - lower
    val = sorted_values[lower] + weight * (sorted_values[upper] - sorted_values[lower])
    return round(float(val), 2)


class ObservabilityDB:
    """Thread-safe SQLite database for traces, latency, token, and cost analytics."""

    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        resolved = Path(db_path) if db_path else get_observability_settings().db_path
        self.db_path = resolved
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS requests (
                    request_id TEXT PRIMARY KEY,
                    trace_id TEXT,
                    endpoint TEXT NOT NULL,
                    method TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    success INTEGER NOT NULL,
                    model TEXT,
                    provider TEXT,
                    question_length INTEGER,
                    top_k INTEGER,
                    source_count INTEGER,
                    api_latency_ms REAL,
                    retrieval_latency_ms REAL,
                    reranking_latency_ms REAL,
                    context_latency_ms REAL,
                    llm_latency_ms REAL,
                    total_latency_ms REAL NOT NULL,
                    error_type TEXT,
                    error_summary TEXT,
                    timestamp_utc TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS trace_spans (
                    span_id TEXT PRIMARY KEY,
                    trace_id TEXT NOT NULL,
                    parent_span_id TEXT,
                    request_id TEXT NOT NULL,
                    operation_name TEXT NOT NULL,
                    start_time_utc TEXT NOT NULL,
                    end_time_utc TEXT NOT NULL,
                    duration_ms REAL NOT NULL,
                    status TEXT NOT NULL,
                    error_details TEXT
                );

                CREATE TABLE IF NOT EXISTS token_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    trace_id TEXT,
                    model TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL,
                    output_tokens INTEGER NOT NULL,
                    total_tokens INTEGER NOT NULL,
                    token_source TEXT NOT NULL,
                    timestamp_utc TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cost_analytics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    trace_id TEXT,
                    model TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL,
                    output_tokens INTEGER NOT NULL,
                    input_price_per_1m_tokens REAL,
                    output_price_per_1m_tokens REAL,
                    input_cost_usd REAL,
                    output_cost_usd REAL,
                    total_cost_usd REAL,
                    pricing_configured INTEGER NOT NULL,
                    timestamp_utc TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_requests_timestamp ON requests(timestamp_utc);
                CREATE INDEX IF NOT EXISTS idx_requests_endpoint ON requests(endpoint);
                CREATE INDEX IF NOT EXISTS idx_requests_trace_id ON requests(trace_id);
                CREATE INDEX IF NOT EXISTS idx_requests_error_type ON requests(error_type);
                CREATE INDEX IF NOT EXISTS idx_spans_request_id ON trace_spans(request_id);
                CREATE INDEX IF NOT EXISTS idx_spans_trace_id ON trace_spans(trace_id);
                CREATE INDEX IF NOT EXISTS idx_tokens_request_id ON token_usage(request_id);
                CREATE INDEX IF NOT EXISTS idx_tokens_timestamp ON token_usage(timestamp_utc);
                CREATE INDEX IF NOT EXISTS idx_cost_request_id ON cost_analytics(request_id);
                CREATE INDEX IF NOT EXISTS idx_cost_model ON cost_analytics(model);
                CREATE INDEX IF NOT EXISTS idx_cost_timestamp ON cost_analytics(timestamp_utc);
                """
            )

    def record_observation(
        self,
        *,
        request_id: str,
        trace_id: Optional[str],
        endpoint: str,
        method: str,
        status_code: int,
        total_latency_ms: float,
        spans: Sequence[Dict[str, Any]] = (),
        token_record: Optional[TokenUsageRecord] = None,
        cost_record: Optional[CostRecord] = None,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        question_length: Optional[int] = None,
        top_k: Optional[int] = None,
        source_count: Optional[int] = None,
        api_latency_ms: Optional[float] = None,
        retrieval_latency_ms: Optional[float] = None,
        reranking_latency_ms: Optional[float] = None,
        context_latency_ms: Optional[float] = None,
        llm_latency_ms: Optional[float] = None,
        error_type: Optional[str] = None,
        error_summary: Optional[str] = None,
        timestamp_utc: Optional[str] = None,
    ) -> None:
        """Persist request analytics, trace spans, token usage, and cost atomically."""
        ts = timestamp_utc or datetime.now(timezone.utc).isoformat()
        success = 1 if 200 <= status_code < 400 else 0

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO requests (
                    request_id, trace_id, endpoint, method, status_code, success,
                    model, provider, question_length, top_k, source_count,
                    api_latency_ms, retrieval_latency_ms, reranking_latency_ms,
                    context_latency_ms, llm_latency_ms, total_latency_ms,
                    error_type, error_summary, timestamp_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    trace_id,
                    endpoint,
                    method,
                    int(status_code),
                    success,
                    model,
                    provider,
                    question_length,
                    top_k,
                    source_count,
                    api_latency_ms,
                    retrieval_latency_ms,
                    reranking_latency_ms,
                    context_latency_ms,
                    llm_latency_ms,
                    float(total_latency_ms),
                    error_type,
                    error_summary,
                    ts,
                ),
            )

            for span in spans:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO trace_spans (
                        span_id, trace_id, parent_span_id, request_id,
                        operation_name, start_time_utc, end_time_utc,
                        duration_ms, status, error_details
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        span["span_id"],
                        span["trace_id"],
                        span.get("parent_span_id"),
                        span["request_id"],
                        span["operation_name"],
                        span["start_time_utc"],
                        span["end_time_utc"],
                        float(span["duration_ms"]),
                        span["status"],
                        span.get("error_details"),
                    ),
                )

            if token_record is not None:
                conn.execute(
                    """
                    INSERT INTO token_usage (
                        request_id, trace_id, model, provider,
                        input_tokens, output_tokens, total_tokens,
                        token_source, timestamp_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        request_id,
                        trace_id,
                        token_record.model,
                        token_record.provider,
                        int(token_record.input_tokens),
                        int(token_record.output_tokens),
                        int(token_record.total_tokens),
                        token_record.token_source,
                        ts,
                    ),
                )

            if cost_record is not None:
                conn.execute(
                    """
                    INSERT INTO cost_analytics (
                        request_id, trace_id, model, provider,
                        input_tokens, output_tokens,
                        input_price_per_1m_tokens, output_price_per_1m_tokens,
                        input_cost_usd, output_cost_usd, total_cost_usd,
                        pricing_configured, timestamp_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        request_id,
                        trace_id,
                        cost_record.model,
                        cost_record.provider,
                        int(cost_record.input_tokens),
                        int(cost_record.output_tokens),
                        cost_record.input_price_per_1m_tokens,
                        cost_record.output_price_per_1m_tokens,
                        cost_record.input_cost_usd,
                        cost_record.output_cost_usd,
                        cost_record.total_cost_usd,
                        1 if cost_record.pricing_configured else 0,
                        ts,
                    ),
                )

    def _date_clause(
        self,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
    ) -> Tuple[str, List[Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if start_utc:
            clauses.append("timestamp_utc >= ?")
            params.append(start_utc)
        if end_utc:
            clauses.append("timestamp_utc <= ?")
            params.append(end_utc)
        if not clauses:
            return "", params
        return "WHERE " + " AND ".join(clauses), params

    def get_summary_stats(
        self,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Compute aggregate KPIs, latency percentiles, RPM, error rate, tokens & costs."""
        where_sql, params = self._date_clause(start_utc, end_utc)

        with self._lock, self._connect() as conn:
            req_rows = conn.execute(
                f"SELECT success, total_latency_ms, timestamp_utc FROM requests {where_sql}",
                params,
            ).fetchall()

            token_row = conn.execute(
                f"""
                SELECT
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    SUM(CASE WHEN token_source = 'actual' THEN 1 ELSE 0 END) AS actual_records,
                    SUM(CASE WHEN token_source = 'estimated' THEN 1 ELSE 0 END) AS estimated_records
                FROM token_usage {where_sql}
                """,
                params,
            ).fetchone()

            cost_row = conn.execute(
                f"""
                SELECT
                    SUM(total_cost_usd) AS total_cost_usd,
                    SUM(CASE WHEN pricing_configured = 1 THEN 1 ELSE 0 END) AS priced_records,
                    SUM(CASE WHEN pricing_configured = 0 THEN 1 ELSE 0 END) AS unpriced_records
                FROM cost_analytics {where_sql}
                """,
                params,
            ).fetchone()

        total_requests = len(req_rows)
        successful = sum(1 for row in req_rows if row["success"] == 1)
        failed = total_requests - successful
        latencies = sorted(float(row["total_latency_ms"]) for row in req_rows)

        avg_latency = round(sum(latencies) / total_requests, 2) if total_requests else None
        p50 = _percentile(latencies, 50)
        p95 = _percentile(latencies, 95)
        p99 = _percentile(latencies, 99)
        error_rate = round(failed / total_requests, 4) if total_requests else 0.0

        # Requests per minute over the last 60 seconds
        one_min_ago = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
        recent_count = sum(1 for row in req_rows if str(row["timestamp_utc"]) >= one_min_ago)

        return {
            "total_requests": total_requests,
            "successful_requests": successful,
            "failed_requests": failed,
            "error_rate": error_rate,
            "requests_per_minute": recent_count,
            "avg_latency_ms": avg_latency,
            "p50_latency_ms": p50,
            "p95_latency_ms": p95,
            "p99_latency_ms": p99,
            "total_input_tokens": int(token_row["input_tokens"] or 0),
            "total_output_tokens": int(token_row["output_tokens"] or 0),
            "total_tokens": int(token_row["total_tokens"] or 0),
            "actual_token_records": int(token_row["actual_records"] or 0),
            "estimated_token_records": int(token_row["estimated_records"] or 0),
            "total_cost_usd": round(float(cost_row["total_cost_usd"]), 8)
            if cost_row["total_cost_usd"] is not None
            else None,
            "priced_records": int(cost_row["priced_records"] or 0),
            "unpriced_records": int(cost_row["unpriced_records"] or 0),
        }

    def get_cost_by_model(
        self,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        where_sql, params = self._date_clause(start_utc, end_utc)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    model,
                    provider,
                    COUNT(*) AS request_count,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    SUM(total_cost_usd) AS total_cost_usd,
                    SUM(CASE WHEN pricing_configured = 1 THEN 1 ELSE 0 END) AS priced_count
                FROM cost_analytics
                {where_sql}
                GROUP BY model, provider
                ORDER BY COALESCE(SUM(total_cost_usd), 0) DESC, request_count DESC
                """,
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def get_requests_timeseries(
        self,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Group requests and average latency by UTC hour bucket."""
        where_sql, params = self._date_clause(start_utc, end_utc)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    SUBSTR(timestamp_utc, 1, 13) || ':00' AS time_bucket,
                    COUNT(*) AS requests,
                    SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) AS errors,
                    ROUND(AVG(total_latency_ms), 2) AS avg_latency_ms
                FROM requests
                {where_sql}
                GROUP BY time_bucket
                ORDER BY time_bucket ASC
                """,
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def get_error_distribution(
        self,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses = ["success = 0"]
        params: List[Any] = []
        if start_utc:
            clauses.append("timestamp_utc >= ?")
            params.append(start_utc)
        if end_utc:
            clauses.append("timestamp_utc <= ?")
            params.append(end_utc)
        where_sql = "WHERE " + " AND ".join(clauses)

        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    COALESCE(error_type, 'http_' || status_code) AS error_category,
                    COUNT(*) AS count
                FROM requests
                {where_sql}
                GROUP BY error_category
                ORDER BY count DESC
                """,
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def get_retrieval_performance(
        self,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
    ) -> Dict[str, Optional[float]]:
        where_sql, params = self._date_clause(start_utc, end_utc)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                f"""
                SELECT
                    AVG(retrieval_latency_ms) AS avg_retrieval_ms,
                    AVG(reranking_latency_ms) AS avg_reranking_ms,
                    AVG(context_latency_ms) AS avg_context_ms,
                    AVG(llm_latency_ms) AS avg_llm_ms,
                    AVG(total_latency_ms) AS avg_total_ms
                FROM requests
                {where_sql}
                """,
                params,
            ).fetchone()
        return {
            key: round(float(row[key]), 2) if row[key] is not None else None
            for key in (
                "avg_retrieval_ms",
                "avg_reranking_ms",
                "avg_context_ms",
                "avg_llm_ms",
                "avg_total_ms",
            )
        }

    def get_recent_traces(
        self,
        limit: int = 50,
        start_utc: Optional[str] = None,
        end_utc: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        where_sql, params = self._date_clause(start_utc, end_utc)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    request_id, trace_id, endpoint, method, status_code, success,
                    model, retrieval_latency_ms, reranking_latency_ms,
                    context_latency_ms, llm_latency_ms, total_latency_ms,
                    source_count, error_type, timestamp_utc
                FROM requests
                {where_sql}
                ORDER BY timestamp_utc DESC
                LIMIT ?
                """,
                [*params, int(limit)],
            ).fetchall()
        return [dict(row) for row in rows]

    def get_spans_for_request(self, request_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    span_id, trace_id, parent_span_id, request_id,
                    operation_name, start_time_utc, end_time_utc,
                    duration_ms, status, error_details
                FROM trace_spans
                WHERE request_id = ?
                ORDER BY start_time_utc ASC
                """,
                (request_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_token_records(self, request_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM token_usage WHERE request_id = ? ORDER BY id ASC",
                (request_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_cost_records(self, request_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cost_analytics WHERE request_id = ? ORDER BY id ASC",
                (request_id,),
            ).fetchall()
        return [dict(row) for row in rows]


_default_db: Optional[ObservabilityDB] = None
_default_db_lock = threading.Lock()


def get_observability_db() -> ObservabilityDB:
    """Return a singleton ObservabilityDB synced to the current OBSERVABILITY_DB_PATH."""
    global _default_db
    target_path = get_observability_settings().db_path
    with _default_db_lock:
        if _default_db is None or _default_db.db_path != target_path:
            _default_db = ObservabilityDB(target_path)
        return _default_db
