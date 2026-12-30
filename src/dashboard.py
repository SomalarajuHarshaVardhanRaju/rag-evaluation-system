"""
Module 17 (Phase 1): Unified RAG Quality Dashboard.

Displays real baseline vs. optimized RAGAS evaluation reports side-by-side:
- Automated Regression Gate PASS / FAIL verdict
- Baseline vs. optimized metric cards with deltas
- Before-and-after comparison bar charts
- Overall score, evaluation status, error counts, and index stats
- Per-question evaluation results and retrieved section inspection
- Optional on-demand live hybrid retrieval score inspection
- CSV and JSON report download buttons

Loads only existing report artifacts — never fabricates missing scores or metadata.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.regression_gate import (
    DEFAULT_THRESHOLDS,
    GateResult,
    evaluate_report_data,
)

REPORTS_DIR = PROJECT_ROOT / "reports"
BASELINE_CSV_PATH = REPORTS_DIR / "baseline_ragas_evaluation_report.csv"
OPTIMIZED_CSV_PATH = REPORTS_DIR / "optimized_ragas_evaluation_report.csv"
OPTIMIZED_JSON_PATH = REPORTS_DIR / "optimized_ragas_evaluation_report.json"
COMPARISON_JSON_PATH = REPORTS_DIR / "retrieval_comparison.json"

METRIC_KEYS = [
    ("faithfulness", "Faithfulness"),
    ("answer_relevancy", "Answer Relevancy"),
    ("context_precision", "Context Precision"),
    ("context_recall", "Context Recall"),
    ("answer_correctness", "Answer Correctness"),
]


# --------------------------------------------------
# DATA LOADERS (NO FABRICATION)
# --------------------------------------------------

def load_json_file(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Load a JSON file safely, returning (data, error_message)."""
    if not path.exists():
        return None, f"Missing file: `{path.relative_to(PROJECT_ROOT)}`"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None, f"Invalid JSON format in `{path.name}` (expected object)."
        return data, None
    except json.JSONDecodeError as error:
        return None, f"Malformed JSON in `{path.name}`: {error}"
    except OSError as error:
        return None, f"Failed to read `{path.name}`: {error}"


def load_csv_file(path: Path) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    """Load a CSV report safely, returning (dataframe, error_message)."""
    if not path.exists():
        return None, f"Missing file: `{path.relative_to(PROJECT_ROOT)}`"
    try:
        df = pd.read_csv(path, encoding="utf-8-sig")
        return df, None
    except Exception as error:
        return None, f"Failed to read `{path.name}`: {error}"


def infer_section_heading(chunk_text: str) -> str:
    """Extract the first non-empty line of a chunk as its display heading."""
    for line in (chunk_text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:90]
    return "Unknown section"


def _fmt_score(value: Any) -> str:
    if value is None or pd.isna(value):
        return "N/A"
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return "N/A"


def _fmt_delta(delta: Any) -> Optional[str]:
    if delta is None or pd.isna(delta):
        return None
    try:
        return f"{float(delta):+.4f}"
    except (TypeError, ValueError):
        return None


# --------------------------------------------------
# PAGE CONFIGURATION
# --------------------------------------------------

st.set_page_config(
    page_title="Unified RAG Quality Dashboard",
    page_icon="📊",
    layout="wide",
)

st.title("📊 Unified RAG Quality Dashboard")
st.caption(
    "Baseline vs. Optimized RAGAS evaluation metrics, automated regression gate, "
    "and per-question retrieval diagnostics."
)

# --------------------------------------------------
# LOAD REPORTS
# --------------------------------------------------

baseline_df, baseline_csv_err = load_csv_file(BASELINE_CSV_PATH)
optimized_df, optimized_csv_err = load_csv_file(OPTIMIZED_CSV_PATH)
optimized_json, optimized_json_err = load_json_file(OPTIMIZED_JSON_PATH)
comparison_json, comparison_json_err = load_json_file(COMPARISON_JSON_PATH)

load_errors = [
    err
    for err in (
        baseline_csv_err,
        optimized_csv_err,
        optimized_json_err,
        comparison_json_err,
    )
    if err
]
if load_errors:
    for err in load_errors:
        st.warning(err)

if optimized_json is None and optimized_df is None:
    st.error(
        "No optimized evaluation reports found. Run `python -m src.evaluation_runner` first."
    )
    st.stop()

# --------------------------------------------------
# SIDEBAR: REGRESSION GATE THRESHOLDS & DOWNLOADS
# --------------------------------------------------

with st.sidebar:
    st.header("🛡️ Regression Gate Thresholds")
    thresholds: Dict[str, float] = {
        "faithfulness": st.slider(
            "Faithfulness ≥", 0.0, 1.0, float(DEFAULT_THRESHOLDS["faithfulness"]), 0.01
        ),
        "context_precision": st.slider(
            "Context Precision ≥",
            0.0,
            1.0,
            float(DEFAULT_THRESHOLDS["context_precision"]),
            0.01,
        ),
        "context_recall": st.slider(
            "Context Recall ≥",
            0.0,
            1.0,
            float(DEFAULT_THRESHOLDS["context_recall"]),
            0.01,
        ),
        "answer_correctness": st.slider(
            "Answer Correctness ≥",
            0.0,
            1.0,
            float(DEFAULT_THRESHOLDS["answer_correctness"]),
            0.01,
        ),
        "overall_score": st.slider(
            "Overall Score ≥",
            0.0,
            1.0,
            float(DEFAULT_THRESHOLDS["overall_score"]),
            0.01,
        ),
    }

    st.divider()
    st.header("📥 Download Reports")

    if OPTIMIZED_CSV_PATH.exists():
        st.download_button(
            label="Optimized CSV Report",
            data=OPTIMIZED_CSV_PATH.read_bytes(),
            file_name=OPTIMIZED_CSV_PATH.name,
            mime="text/csv",
            use_container_width=True,
        )

    if OPTIMIZED_JSON_PATH.exists():
        st.download_button(
            label="Optimized JSON Report",
            data=OPTIMIZED_JSON_PATH.read_bytes(),
            file_name=OPTIMIZED_JSON_PATH.name,
            mime="application/json",
            use_container_width=True,
        )

    if BASELINE_CSV_PATH.exists():
        st.download_button(
            label="Baseline CSV Report",
            data=BASELINE_CSV_PATH.read_bytes(),
            file_name=BASELINE_CSV_PATH.name,
            mime="text/csv",
            use_container_width=True,
        )

    if COMPARISON_JSON_PATH.exists():
        st.download_button(
            label="Retrieval Comparison JSON",
            data=COMPARISON_JSON_PATH.read_bytes(),
            file_name=COMPARISON_JSON_PATH.name,
            mime="application/json",
            use_container_width=True,
        )

# --------------------------------------------------
# AUTOMATED REGRESSION GATE BANNER
# --------------------------------------------------

gate_result: Optional[GateResult] = None
if optimized_json is not None:
    gate_result = evaluate_report_data(
        report_data=optimized_json,
        thresholds=thresholds,
        report_path=str(OPTIMIZED_JSON_PATH),
    )

    if gate_result.passed:
        st.success(
            "🛡️ **Regression Gate: PASS** — All configured quality thresholds met."
        )
    else:
        st.error(
            "🛡️ **Regression Gate: FAIL** — "
            + " | ".join(gate_result.errors)
        )

# --------------------------------------------------
# RUN METADATA & STATUS
# --------------------------------------------------

metadata = (optimized_json or {}).get("metadata", {})
summary = (optimized_json or {}).get("summary", {})
overall_comp = (comparison_json or {}).get("overall", {})
index_changes = (comparison_json or {}).get("index_changes", {})

status_col1, status_col2, status_col3, status_col4 = st.columns(4)

with status_col1:
    overall_opt = summary.get("overall_average")
    overall_base = overall_comp.get("baseline")
    delta_overall = (
        overall_opt - overall_base
        if overall_opt is not None and overall_base is not None
        else None
    )
    st.metric(
        "Overall Score",
        _fmt_score(overall_opt),
        delta=_fmt_delta(delta_overall),
    )

with status_col2:
    st.metric(
        "Quality Band",
        summary.get("quality_band") or "N/A",
        delta=(
            f"from {overall_comp.get('baseline_quality_band')}"
            if overall_comp.get("baseline_quality_band")
            else None
        ),
    )

with status_col3:
    total_samples = summary.get("total_samples")
    sample_errors = summary.get("samples_with_errors")
    base_errors = overall_comp.get("baseline_samples_with_errors")
    st.metric(
        "Samples w/ Errors",
        f"{sample_errors if sample_errors is not None else 'N/A'} / {total_samples if total_samples is not None else 'N/A'}",
        delta=(
            f"Baseline had {base_errors}"
            if base_errors is not None
            else None
        ),
        delta_color="off",
    )

with status_col4:
    duration = metadata.get("duration_seconds")
    st.metric(
        "Evaluation Status",
        "COMPLETE" if optimized_json is not None else "PARTIAL",
        delta=f"{duration:.1f}s" if isinstance(duration, (int, float)) else None,
        delta_color="off",
    )

with st.expander("Run Metadata & Index Optimization Summary", expanded=False):
    meta_col, idx_col = st.columns(2)
    with meta_col:
        st.write("**Latest Evaluation Run**")
        st.write(f"- RAGAS Version: `{metadata.get('ragas_version', 'N/A')}`")
        st.write(f"- Judge LLM: `{metadata.get('gemini_model', 'N/A')}`")
        st.write(f"- Embedding Model: `{metadata.get('gemini_embedding_model', 'N/A')}`")
        st.write(f"- Top-K: `{metadata.get('top_k', 'N/A')}` | Strictness: `{metadata.get('strictness', 'N/A')}`")
        st.write(f"- Timestamp (UTC): `{metadata.get('timestamp_utc', 'N/A')}`")
    with idx_col:
        st.write("**Vector Index Changes**")
        if index_changes:
            st.write(
                f"- Chunks Before: `{index_changes.get('before_total_chunks', 'N/A')}` "
                f"(`{index_changes.get('before_unique_chunks', 'N/A')}` unique)"
            )
            st.write(
                f"- Chunks After: `{index_changes.get('after_total_chunks', 'N/A')}` "
                f"(`{index_changes.get('after_unique_chunks', 'N/A')}` unique, "
                f"`{index_changes.get('duplicate_chunks_after', 'N/A')}` duplicates)"
            )
            st.write(f"- Method: {index_changes.get('retrieval_method_after', 'N/A')}")
            if index_changes.get("backup_directory"):
                st.write(f"- Backup: `{index_changes['backup_directory']}`")
        else:
            st.info("`retrieval_comparison.json` not available.")

# --------------------------------------------------
# BASELINE VS OPTIMIZED METRIC CARDS
# --------------------------------------------------

st.divider()
st.subheader("📈 Baseline vs. Optimized RAGAS Metrics")

comp_metrics = (comparison_json or {}).get("metrics", {})
opt_metrics = summary.get("metrics", {})

card_cols = st.columns(len(METRIC_KEYS))
for col, (metric_key, label) in zip(card_cols, METRIC_KEYS):
    opt_val = (opt_metrics.get(metric_key) or {}).get("mean")
    if opt_val is None and metric_key in comp_metrics:
        opt_val = comp_metrics[metric_key].get("optimized")

    base_val = (comp_metrics.get(metric_key) or {}).get("baseline")
    if base_val is None and baseline_df is not None and metric_key in baseline_df.columns:
        valid_base = baseline_df[metric_key].dropna()
        if not valid_base.empty:
            base_val = float(valid_base.mean())

    delta_val = (
        opt_val - base_val
        if opt_val is not None and base_val is not None
        else None
    )

    with col:
        st.metric(
            label=label,
            value=_fmt_score(opt_val),
            delta=_fmt_delta(delta_val),
        )
        if base_val is not None:
            st.caption(f"Baseline: {base_val:.4f}")
        err_cnt = (opt_metrics.get(metric_key) or {}).get("error_count")
        if err_cnt is not None:
            st.caption(f"Errors: {err_cnt}")

# --------------------------------------------------
# BEFORE-AND-AFTER CHARTS
# --------------------------------------------------

st.divider()
st.subheader("📊 Before-and-After Comparison")

chart_rows: List[Dict[str, Any]] = []
for metric_key, label in METRIC_KEYS:
    opt_val = (opt_metrics.get(metric_key) or {}).get("mean")
    base_val = (comp_metrics.get(metric_key) or {}).get("baseline")
    if base_val is None and baseline_df is not None and metric_key in baseline_df.columns:
        valid_base = baseline_df[metric_key].dropna()
        if not valid_base.empty:
            base_val = float(valid_base.mean())
    row: Dict[str, Any] = {"Metric": label}
    if base_val is not None:
        row["Baseline"] = round(float(base_val), 4)
    if opt_val is not None:
        row["Optimized"] = round(float(opt_val), 4)
    chart_rows.append(row)

if overall_base is not None or overall_opt is not None:
    overall_row: Dict[str, Any] = {"Metric": "Overall Score"}
    if overall_base is not None:
        overall_row["Baseline"] = round(float(overall_base), 4)
    if overall_opt is not None:
        overall_row["Optimized"] = round(float(overall_opt), 4)
    chart_rows.append(overall_row)

chart_df = pd.DataFrame(chart_rows).set_index("Metric")

left_chart, right_chart = st.columns([3, 2])
with left_chart:
    st.write("**RAGAS Metrics: Baseline vs. Optimized**")
    st.bar_chart(chart_df, height=340)

with right_chart:
    st.write("**Per-Question Overall Score**")
    per_q_comp = (comparison_json or {}).get("per_question", [])
    if per_q_comp:
        pq_rows = []
        for item in per_q_comp:
            pq_rows.append(
                {
                    "Question ID": item.get("id", ""),
                    "Baseline": item.get("baseline_overall"),
                    "Optimized": item.get("optimized_overall"),
                }
            )
        pq_df = pd.DataFrame(pq_rows).set_index("Question ID")
        st.bar_chart(pq_df, height=340)
    elif optimized_df is not None and "overall_score" in optimized_df.columns:
        pq_df = optimized_df[["id", "overall_score"]].set_index("id")
        st.bar_chart(pq_df, height=340)
    else:
        st.info("Per-question comparison data not available.")

# --------------------------------------------------
# REGRESSION GATE DETAIL TABLE
# --------------------------------------------------

if gate_result is not None:
    st.divider()
    st.subheader("🛡️ Regression Gate Checks")
    gate_rows = [
        {
            "Metric": check.label,
            "Actual": _fmt_score(check.actual),
            "Threshold": f">= {check.threshold:.4f}",
            "Status": "PASS" if check.passed else "FAIL",
        }
        for check in gate_result.checks
    ]
    st.dataframe(
        pd.DataFrame(gate_rows),
        use_container_width=True,
        hide_index=True,
    )

# --------------------------------------------------
# PER-QUESTION RESULTS & RETRIEVED SECTION DRILL-DOWN
# --------------------------------------------------

st.divider()
st.subheader("📋 Per-Question Evaluation Results")

if optimized_df is not None:
    display_cols = [
        col
        for col in [
            "id",
            "category",
            "question",
            "faithfulness",
            "answer_relevancy",
            "context_precision",
            "context_recall",
            "answer_correctness",
            "overall_score",
            "sources",
            "errors",
        ]
        if col in optimized_df.columns
    ]
    st.dataframe(
        optimized_df[display_cols],
        use_container_width=True,
        hide_index=True,
    )

results_list: List[Dict[str, Any]] = (optimized_json or {}).get("results", [])
if results_list:
    st.subheader("🔍 Question & Retrieved Context Inspector")
    labels = [
        f"{item.get('id', '?')} — {item.get('category', 'General')} (Score: {_fmt_score(item.get('overall_score'))})"
        for item in results_list
    ]
    selected_idx = st.selectbox(
        "Select an evaluation question to inspect",
        options=list(range(len(results_list))),
        format_func=lambda idx: labels[idx],
    )
    selected = results_list[selected_idx]

    st.markdown(f"**Question:** {selected.get('question', 'N/A')}")
    st.markdown(f"**Ground Truth:** {selected.get('ground_truth', 'N/A')}")
    st.markdown(f"**Generated Answer:** {selected.get('answer', 'N/A')}")

    s_cols = st.columns(6)
    for col, (metric_key, label) in zip(s_cols[:5], METRIC_KEYS):
        col.metric(label, _fmt_score(selected.get(metric_key)))
    s_cols[5].metric("Overall", _fmt_score(selected.get("overall_score")))

    errors = selected.get("errors") or []
    if errors:
        st.error("Recorded metric errors: " + " | ".join(errors))

    st.markdown("**Retrieved Contexts in Saved Report**")
    retrieved_contexts = selected.get("retrieved_contexts") or []
    if retrieved_contexts:
        for rank, ctx_text in enumerate(retrieved_contexts, start=1):
            heading = infer_section_heading(ctx_text)
            with st.expander(f"Rank #{rank} — {heading}", expanded=(rank == 1)):
                st.write(ctx_text)
    else:
        st.info("No retrieved contexts recorded for this entry.")

    st.caption(
        "Note: Saved RAGAS JSON reports store the retrieved chunk text and sources, "
        "not per-chunk Dense/BM25/RRF/Rerank scores. Use the button below to run "
        "the current hybrid retriever live (makes one Gemini embedding API call)."
    )

    if st.button("🔎 Inspect Live Hybrid Retrieval Scores for This Question"):
        with st.spinner("Running live hybrid retrieval + local reranking..."):
            try:
                from src.retriever import get_retriever

                retriever = get_retriever(k=int(metadata.get("top_k", 3) or 3))
                live_docs = retriever.invoke(selected["question"])
                score_rows = []
                for rank, doc in enumerate(live_docs, start=1):
                    meta = doc.metadata or {}
                    score_rows.append(
                        {
                            "Rank": rank,
                            "Section": meta.get("section", "N/A"),
                            "Page": meta.get(
                                "page_number", int(meta.get("page", 0)) + 1
                            ),
                            "Rerank Score": meta.get("rerank_score", "N/A"),
                            "RRF Score": meta.get("rrf_score", "N/A"),
                            "Dense Score": meta.get("dense_score", "N/A"),
                            "BM25 Score": meta.get("bm25_score", "N/A"),
                            "Chunk Type": meta.get("chunk_type", "N/A"),
                        }
                    )
                st.dataframe(
                    pd.DataFrame(score_rows),
                    use_container_width=True,
                    hide_index=True,
                )
            except Exception as error:
                st.error(f"Live retrieval inspection failed: {error}")

# --------------------------------------------------
# OBSERVABILITY, TRACING & COST ANALYTICS (MODULE 19)
# --------------------------------------------------

st.divider()
st.header("🛰️ Production Observability, Tracing & Cost Analytics")
st.caption(
    "Live telemetry from the persistent SQLite observability store (no fabricated data). "
    "Sensitive prompts, document contents, and API keys are never stored."
)

from datetime import date, datetime, timedelta, timezone
from src.observability_config import get_observability_settings
from src.observability_db import ObservabilityDB

obs_settings = get_observability_settings()
obs_db_path = obs_settings.db_path

filter_col1, filter_col2, filter_col3 = st.columns([2, 2, 2])
with filter_col1:
    date_preset = st.selectbox(
        "Date Filter",
        options=["All Time", "Today (UTC)", "Last 7 Days", "Last 30 Days", "Custom"],
        index=0,
    )

start_utc_filter: Optional[str] = None
end_utc_filter: Optional[str] = None
today_utc = datetime.now(timezone.utc).date()

if date_preset == "Today (UTC)":
    start_utc_filter = f"{today_utc.isoformat()}T00:00:00"
    end_utc_filter = f"{today_utc.isoformat()}T23:59:59.999999"
elif date_preset == "Last 7 Days":
    start_utc_filter = f"{(today_utc - timedelta(days=7)).isoformat()}T00:00:00"
elif date_preset == "Last 30 Days":
    start_utc_filter = f"{(today_utc - timedelta(days=30)).isoformat()}T00:00:00"
elif date_preset == "Custom":
    with filter_col2:
        custom_start = st.date_input("Start Date (UTC)", value=today_utc - timedelta(days=7))
    with filter_col3:
        custom_end = st.date_input("End Date (UTC)", value=today_utc)
    start_utc_filter = f"{custom_start.isoformat()}T00:00:00"
    end_utc_filter = f"{custom_end.isoformat()}T23:59:59.999999"

if not obs_db_path.exists():
    st.info(
        f"No observability database found yet at `{obs_db_path}`. "
        "Send requests to the FastAPI service (`uvicorn src.api:app`) to populate live telemetry."
    )
else:
    obs_db = ObservabilityDB(obs_db_path)
    obs_summary = obs_db.get_summary_stats(start_utc=start_utc_filter, end_utc=end_utc_filter)

    if obs_summary["total_requests"] == 0:
        st.info("No API requests recorded for the selected date range.")
    else:
        # Row 1: Core request & latency KPIs
        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Total Requests", obs_summary["total_requests"])
        k2.metric("Successful", obs_summary["successful_requests"])
        k3.metric("Failed", obs_summary["failed_requests"])
        k4.metric(
            "Avg Latency",
            f"{obs_summary['avg_latency_ms']:.1f} ms"
            if obs_summary["avg_latency_ms"] is not None
            else "N/A",
        )
        k5.metric(
            "P95 Latency",
            f"{obs_summary['p95_latency_ms']:.1f} ms"
            if obs_summary["p95_latency_ms"] is not None
            else "N/A",
            delta=(
                f"P50: {obs_summary['p50_latency_ms']:.1f}ms | P99: {obs_summary['p99_latency_ms']:.1f}ms"
                if obs_summary["p50_latency_ms"] is not None and obs_summary["p99_latency_ms"] is not None
                else None
            ),
            delta_color="off",
        )

        # Row 2: Tokens & Cost KPIs
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(
            "Total Tokens",
            f"{obs_summary['total_tokens']:,}",
            delta=(
                f"Actual: {obs_summary['actual_token_records']} | "
                f"Est: {obs_summary['estimated_token_records']}"
            ),
            delta_color="off",
        )
        total_cost = obs_summary["total_cost_usd"]
        c2.metric(
            "Total Estimated Cost",
            f"${total_cost:.6f}" if total_cost is not None else "Unconfigured",
            delta=(
                f"{obs_summary['unpriced_records']} unpriced record(s)"
                if obs_summary["unpriced_records"] > 0
                else None
            ),
            delta_color="off",
        )
        c3.metric("Requests / Min (60s)", obs_summary["requests_per_minute"])
        c4.metric("Error Rate", f"{obs_summary['error_rate'] * 100:.2f}%")

        # Time-series charts
        ts_rows = obs_db.get_requests_timeseries(start_utc=start_utc_filter, end_utc=end_utc_filter)
        if ts_rows:
            ts_df = pd.DataFrame(ts_rows).set_index("time_bucket")
            tc1, tc2 = st.columns(2)
            with tc1:
                st.write("**Requests & Errors Over Time**")
                st.bar_chart(ts_df[["requests", "errors"]], height=280)
            with tc2:
                st.write("**Average Latency Over Time (ms)**")
                st.line_chart(ts_df[["avg_latency_ms"]], height=280)

        # Cost by model, Error distribution, Retrieval stage performance
        oc1, oc2, oc3 = st.columns(3)
        with oc1:
            st.write("**Cost by Model**")
            cost_rows = obs_db.get_cost_by_model(start_utc=start_utc_filter, end_utc=end_utc_filter)
            if cost_rows:
                cost_df = pd.DataFrame(cost_rows)
                st.dataframe(cost_df, use_container_width=True, hide_index=True)
            else:
                st.caption("No model token/cost records yet.")

        with oc2:
            st.write("**Error Distribution**")
            err_rows = obs_db.get_error_distribution(start_utc=start_utc_filter, end_utc=end_utc_filter)
            if err_rows:
                err_df = pd.DataFrame(err_rows).set_index("error_category")
                st.bar_chart(err_df, height=240)
            else:
                st.caption("No errors recorded in this window.")

        with oc3:
            st.write("**Retrieval & Pipeline Performance (avg ms)**")
            perf = obs_db.get_retrieval_performance(start_utc=start_utc_filter, end_utc=end_utc_filter)
            perf_items = [
                {"Stage": label, "Avg ms": perf.get(key)}
                for key, label in [
                    ("avg_retrieval_ms", "Hybrid Retrieval"),
                    ("avg_reranking_ms", "Reranking"),
                    ("avg_context_ms", "Context Build"),
                    ("avg_llm_ms", "LLM Generation"),
                    ("avg_total_ms", "Total"),
                ]
                if perf.get(key) is not None
            ]
            if perf_items:
                st.bar_chart(pd.DataFrame(perf_items).set_index("Stage"), height=240)
            else:
                st.caption("No stage timing data yet.")

        # Recent request traces & span waterfall
        st.subheader("🧬 Recent Request Traces")
        recent_traces = obs_db.get_recent_traces(
            limit=50,
            start_utc=start_utc_filter,
            end_utc=end_utc_filter,
        )
        if recent_traces:
            st.dataframe(
                pd.DataFrame(recent_traces),
                use_container_width=True,
                hide_index=True,
            )

            trace_labels = [
                f"{row['request_id']} | {row['method']} {row['endpoint']} ({row['status_code']}, {row['total_latency_ms']:.1f}ms)"
                for row in recent_traces
            ]
            chosen_idx = st.selectbox(
                "Inspect spans for request",
                options=list(range(len(recent_traces))),
                format_func=lambda idx: trace_labels[idx],
                key="obs_trace_select",
            )
            chosen_req_id = recent_traces[chosen_idx]["request_id"]
            spans = obs_db.get_spans_for_request(chosen_req_id)
            if spans:
                st.dataframe(
                    pd.DataFrame(spans),
                    use_container_width=True,
                    hide_index=True,
                )
            else:
                st.caption("No spans recorded for this request.")

# --------------------------------------------------
# SLO STATUS & ERROR BUDGETS (MODULE 25)
# --------------------------------------------------

st.divider()
st.subheader("🎯 SLO Status & Error Budgets")
st.caption(
    "Computed from real telemetry in the SQLite observability database against `config/slos.json`. "
    "Unavailable metrics are explicitly marked rather than fabricated."
)

try:
    from src.slo_engine import evaluate_slos

    slo_report = evaluate_slos(db_path=obs_db_path)
    overall_slo = slo_report["overall_status"]
    if overall_slo == "PASS":
        st.success(f"Overall SLO Status: **PASS** ({slo_report['window_days']}-day window)")
    elif overall_slo == "BREACH":
        st.error(
            f"Overall SLO Status: **BREACH** — Breached: {', '.join(slo_report['breaches'])}"
        )
    else:
        st.info(
            "Overall SLO Status: **NO DATA** — No API telemetry recorded yet in the configured window."
        )

    slo_display_rows = []
    for item in slo_report["slos"]:
        if item["actual"] is None:
            actual_display = "No data yet"
        elif item["unit"] == "ratio":
            actual_display = f"{item['actual'] * 100:.2f}%"
        else:
            actual_display = f"{item['actual']:.1f} ms"

        target_display = (
            f"{item['comparator']} {item['target'] * 100:.2f}%"
            if item["unit"] == "ratio"
            else f"{item['comparator']} {item['target']:.0f} ms"
        )
        budget_display = (
            f"{item['error_budget_remaining_pct']:.1f}%"
            if item["error_budget_remaining_pct"] is not None
            else "N/A"
        )
        slo_display_rows.append(
            {
                "SLI": item["name"],
                "Target": target_display,
                "Actual": actual_display,
                "Samples": item["sample_count"],
                "Error Budget Left": budget_display,
                "Status": item["status"],
            }
        )
    st.dataframe(
        pd.DataFrame(slo_display_rows),
        use_container_width=True,
        hide_index=True,
    )
except Exception as slo_error:
    st.warning(f"Unable to evaluate SLOs: {slo_error}")

# --------------------------------------------------
# FOOTER
# --------------------------------------------------

st.divider()
st.caption(
    "Unified RAG Evaluation System | Module 25 | "
    "Gemini + LangChain + ChromaDB + Hybrid BM25/RRF + OpenTelemetry + Prometheus + SLOs + RAGAS 0.4.4"
)
