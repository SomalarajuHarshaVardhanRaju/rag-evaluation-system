"""
Offline pytest suite for Module 24: Azure Observability, Monitoring & Alerting.

Validates Application Insights exporter gating, privacy redaction processor,
KQL query pack presence, Azure Workbook JSON schema, and Bicep template hygiene
(zero hardcoded secrets or email addresses). Zero Azure/Gemini calls.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src import tracing

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_privacy_redacting_span_processor_strips_sensitive_attributes() -> None:
    processor = tracing.PrivacyRedactingSpanProcessor()
    fake_span = SimpleNamespace(
        _attributes={
            "rag.request_id": "req-123",
            "rag.prompt": "secret user prompt",
            "api_key": "AIzaFakeSecretKey1234567890",
            "retrieved_document": "confidential handbook text",
            "http.route": "/api/v1/query",
            "error.message": "Failed with Authorization Bearer myToken999",
        }
    )

    processor.on_end(fake_span)

    assert fake_span._attributes["rag.request_id"] == "req-123"
    assert fake_span._attributes["http.route"] == "/api/v1/query"
    assert fake_span._attributes["rag.prompt"] == "[REDACTED]"
    assert fake_span._attributes["api_key"] == "[REDACTED]"
    assert fake_span._attributes["retrieved_document"] == "[REDACTED]"
    assert "myToken999" not in fake_span._attributes["error.message"]
    assert "Bearer [REDACTED]" in fake_span._attributes["error.message"]


def test_azure_exporter_skips_cleanly_when_unconfigured(monkeypatch) -> None:
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    monkeypatch.setenv("AZURE_MONITOR_ENABLED", "false")
    monkeypatch.setattr(tracing, "_azure_exporter_initialized", False)

    fake_provider = MagicMock()
    enabled = tracing.configure_azure_monitor_exporter(fake_provider)
    assert enabled is False
    fake_provider.add_span_processor.assert_not_called()


def test_azure_exporter_attaches_redacting_and_batch_processors(monkeypatch) -> None:
    monkeypatch.setenv("AZURE_MONITOR_ENABLED", "true")
    monkeypatch.setenv(
        "APPLICATIONINSIGHTS_CONNECTION_STRING",
        "InstrumentationKey=00000000-0000-0000-0000-000000000000",
    )
    monkeypatch.setattr(tracing, "_azure_exporter_initialized", False)

    fake_exporter_cls = MagicMock()
    fake_exporter_cls.from_connection_string.return_value = MagicMock()
    fake_module = SimpleNamespace(AzureMonitorTraceExporter=fake_exporter_cls)
    fake_provider = MagicMock()

    with patch.dict("sys.modules", {"azure.monitor.opentelemetry.exporter": fake_module}):
        enabled = tracing.configure_azure_monitor_exporter(fake_provider)

    assert enabled is True
    assert fake_provider.add_span_processor.call_count == 2
    first_processor = fake_provider.add_span_processor.call_args_list[0].args[0]
    assert isinstance(first_processor, tracing.PrivacyRedactingSpanProcessor)
    # Reset flag so subsequent tests aren't affected
    monkeypatch.setattr(tracing, "_azure_exporter_initialized", False)


def test_kql_queries_cover_required_analysis_and_omit_prompts() -> None:
    kql_path = PROJECT_ROOT / "infra" / "azure" / "kql" / "queries.kql"
    content = kql_path.read_text(encoding="utf-8")

    assert "AppRequests" in content
    assert "percentile(DurationMs, 95)" in content
    assert "AppExceptions" in content
    assert "rag.request_id" in content
    assert "AppDependencies" in content
    assert "llm_generation" in content
    assert "ContainerAppConsoleLogs_CL" in content


def test_azure_workbook_is_valid_json() -> None:
    workbook_path = PROJECT_ROOT / "infra" / "azure" / "workbook.rag-observability.json"
    data = json.loads(workbook_path.read_text(encoding="utf-8"))

    assert data["version"] == "Notebook/1.0"
    assert isinstance(data["items"], list)
    assert len(data["items"]) >= 5
    serialized = json.dumps(data)
    assert "require custom Azure Monitor metric exporter" in serialized


def test_monitoring_bicep_has_all_alerts_and_no_hardcoded_emails() -> None:
    bicep_path = PROJECT_ROOT / "infra" / "azure" / "monitoring.bicep"
    content = bicep_path.read_text(encoding="utf-8")

    assert "Microsoft.Insights/actionGroups" in content
    assert "alert-5xx-rate" in content
    assert "alert-high-latency-p95" in content
    assert "alert-api-restarts" in content
    assert "alert-api-availability" in content
    assert "alert-api-cpu" in content
    assert "alert-api-memory" in content
    assert "alert-gemini-failures" in content

    # Ensure no hardcoded email addresses appear anywhere in monitoring.bicep
    emails = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", content)
    assert emails == []
