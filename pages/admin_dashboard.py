"""
Module 40: Enterprise GenAI Platform Admin Dashboard (Streamlit).

Unified console aggregating:
- System Overview
- RAG Evaluation (RAGAS baseline vs optimized)
- Agent Monitoring & Model Metrics
- Cost Metrics & Observability
- User / RBAC Role Overview
- Document Management
- Security & Guardrails Overview
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.enterprise_auth import ROLE_PERMISSIONS
from src.model_registry import create_default_model_registry
from src.observability_config import get_observability_settings
from src.observability_db import ObservabilityDB
from src.slo_engine import evaluate_slos
from src.vector_db_optimizer import list_collections

st.set_page_config(page_title="Enterprise GenAI Admin Platform", page_icon="🏢", layout="wide")
st.title("🏢 Enterprise GenAI Platform — Admin Console")
st.caption("Unified administration for RAG, Evaluation, Agents, Models, Costs, RBAC, Documents & Security.")

tabs = st.tabs(
    [
        "System Overview",
        "RAG Evaluation",
        "Model Registry",
        "Cost & SLOs",
        "Users & RBAC",
        "Documents & Vectors",
        "Security & Guardrails",
    ]
)

with tabs[0]:
    st.subheader("System Health & SLOs")
    obs_settings = get_observability_settings()
    slo = evaluate_slos(db_path=obs_settings.db_path)
    c1, c2, c3 = st.columns(3)
    c1.metric("SLO Status", slo["overall_status"])
    c2.metric("Observability DB Present", "Yes" if obs_settings.db_path.exists() else "No")
    c3.metric("OTel Enabled", "Yes" if obs_settings.otel_enabled else "No")

with tabs[1]:
    st.subheader("Latest RAGAS Evaluation")
    report_path = PROJECT_ROOT / "reports" / "optimized_ragas_evaluation_report.json"
    if report_path.exists():
        data = json.loads(report_path.read_text(encoding="utf-8"))
        summary = data.get("summary", {})
        st.metric("Overall Score", summary.get("overall_average", "N/A"))
        rows = [
            {"Metric": k, "Mean": v.get("mean"), "Valid": v.get("valid_count")}
            for k, v in (summary.get("metrics") or {}).items()
        ]
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.info("No saved evaluation report found.")

with tabs[2]:
    st.subheader("Registered Models")
    reg = create_default_model_registry()
    st.dataframe(
        pd.DataFrame(
            [
                {"Model": m.model_id, "Provider": m.provider, "Tier": m.tier, "Max Context": m.max_context_tokens}
                for m in reg.list_models()
            ]
        ),
        use_container_width=True,
        hide_index=True,
    )

with tabs[3]:
    st.subheader("Cost Analytics & Telemetry")
    obs_path = get_observability_settings().db_path
    if obs_path.exists():
        db = ObservabilityDB(obs_path)
        s = db.get_summary_stats()
        st.metric("Total Requests", s["total_requests"])
        st.metric("Total Tokens", f"{s['total_tokens']:,}")
        st.metric("Estimated Cost", f"${s['total_cost_usd']:.6f}" if s["total_cost_usd"] is not None else "Pricing not configured.")
    else:
        st.info("No telemetry database present yet.")

with tabs[4]:
    st.subheader("RBAC Role Permissions Matrix")
    rows = [{"Role": role, "Permissions": ", ".join(sorted(perms))} for role, perms in ROLE_PERMISSIONS.items()]
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

with tabs[5]:
    st.subheader("ChromaDB Collections")
    chroma_dir = PROJECT_ROOT / "data" / "chroma_db"
    if chroma_dir.exists():
        try:
            cols = list_collections(chroma_dir)
            st.dataframe(pd.DataFrame(cols), use_container_width=True, hide_index=True)
        except Exception as err:
            st.warning(f"Unable to read ChromaDB collections: {err}")
    else:
        st.info("No ChromaDB storage directory found.")

with tabs[6]:
    st.subheader("Security & Guardrails Controls")
    st.write("- API Key authentication (`hmac.compare_digest`) + HS256 JWT RBAC")
    st.write("- Prompt injection delimiter boundaries (`<retrieved_documents>...</retrieved_documents>`)")
    st.write("- PII detection & redaction, citation validation & restricted topic checks")
    st.write("- Gemini retry backoff, timeout, and CLOSED/OPEN/HALF_OPEN circuit breaker")
