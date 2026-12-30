-- Module 49: Alembic-compatible PostgreSQL / SQLite telemetry schema migration (001)
CREATE TABLE IF NOT EXISTS telemetry_requests (
    request_id VARCHAR(128) PRIMARY KEY,
    tenant_id VARCHAR(128),
    endpoint VARCHAR(128) NOT NULL,
    status_code INTEGER NOT NULL,
    total_latency_ms DOUBLE PRECISION NOT NULL,
    model VARCHAR(128),
    total_tokens INTEGER,
    total_cost_usd DOUBLE PRECISION,
    timestamp_utc VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tel_req_ts ON telemetry_requests (timestamp_utc);
CREATE INDEX IF NOT EXISTS idx_tel_req_tenant ON telemetry_requests (tenant_id);

CREATE TABLE IF NOT EXISTS telemetry_audit_logs (
    id SERIAL PRIMARY KEY,
    actor VARCHAR(128) NOT NULL,
    tenant_id VARCHAR(128) NOT NULL,
    action VARCHAR(128) NOT NULL,
    outcome VARCHAR(32) NOT NULL,
    detail TEXT,
    timestamp_utc VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tel_audit_tenant ON telemetry_audit_logs (tenant_id);
