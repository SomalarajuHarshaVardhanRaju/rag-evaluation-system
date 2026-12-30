"""
Module 17 (Phase 4): Unified Conversational RAG Streamlit Application.

Reuses the project's single source of truth modules:
- src/chunking.py     -> section-aware chunking, glyph normalization, SHA-256 IDs
- src/vector_store.py -> persistent ChromaDB (shared `employee_handbook` collection)
- src/retriever.py    -> Hybrid Search (Dense + BM25 + RRF) + local reranking
- src/rag_pipeline.py -> shared Gemini LLM, response text extraction & citations

Preserves:
- Multi-PDF upload with deduplication
- Conversational memory & query contextualization
- Source citations with section/page/retrieval score details
- Persistent ChromaDB storage (no second conflicting collection)
- Session-based conversation controls
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from langchain_community.document_loaders import PyPDFLoader
from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.chunking import split_documents
from src.observability_config import get_observability_settings
from src.observability_db import ObservabilityDB
from src.rag_pipeline import extract_text, format_sources, llm
from src.retriever import get_retriever
from src.vector_store import (
    CHROMA_PATH,
    COLLECTION_NAME,
    add_documents_to_vector_store,
    get_collection_stats,
)

load_dotenv(PROJECT_ROOT / ".env")

# --------------------------------------------------
# PAGE CONFIGURATION
# --------------------------------------------------

st.set_page_config(
    page_title="Conversational RAG System",
    page_icon="🤖",
    layout="wide",
)

st.title("🤖 Conversational RAG Evaluation System")
st.caption(
    "Multi-PDF question answering with Gemini, persistent ChromaDB, "
    "hybrid BM25 + dense search, RRF fusion, local reranking, and conversational memory."
)

# --------------------------------------------------
# PDF INGESTION (REUSES src/chunking.py & src/vector_store.py)
# --------------------------------------------------

def load_pdf(uploaded_file: Any) -> List[Document]:
    """Load an uploaded PDF file into LangChain Documents while preserving filename."""
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temp_file:
        temp_file.write(uploaded_file.getvalue())
        temp_path = temp_file.name

    try:
        documents = PyPDFLoader(temp_path).load()
        for document in documents:
            document.metadata["source"] = uploaded_file.name
        return documents
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def ingest_uploaded_pdf(uploaded_file: Any) -> Dict[str, int]:
    """Load, section-chunk, deduplicate, and store an uploaded PDF."""
    documents = load_pdf(uploaded_file)
    chunks = split_documents(documents)
    _, added_count, skipped_count = add_documents_to_vector_store(
        chunks=chunks,
        collection_name=COLLECTION_NAME,
        persist_directory=CHROMA_PATH,
    )
    return {
        "total_chunks": len(chunks),
        "added": added_count,
        "skipped": skipped_count,
    }


# --------------------------------------------------
# CONVERSATION HISTORY & CONTEXTUALIZATION
# --------------------------------------------------

def get_chat_history(max_messages: int = 8) -> str:
    """Format recent session conversation turns excluding the latest user prompt."""
    messages = st.session_state.messages
    previous_messages = messages[:-1][-max_messages:]

    history: List[str] = []
    for message in previous_messages:
        role = message["role"]
        content = message["content"]
        if role == "user":
            history.append(f"User: {content}")
        elif role == "assistant":
            history.append(f"Assistant: {content}")

    return "\n".join(history)


def contextualize_question(question: str, chat_history: str) -> str:
    """Rewrite a follow-up question into a standalone retrieval query."""
    if not chat_history.strip():
        return question

    contextualization_prompt = ChatPromptTemplate.from_template(
        """
You are a query contextualization assistant.

Your task is to rewrite the latest user question
as a standalone question using the conversation history.

Rules:
- Resolve pronouns and references using history.
- Preserve the user's original intent.
- Do not answer the question.
- Do not add unrelated information.
- If the question is already standalone, keep it unchanged.
- Return only the rewritten question.

Conversation History:
{chat_history}

Latest Question:
{question}

Standalone Question:
"""
    )

    response = llm.invoke(
        contextualization_prompt.invoke(
            {
                "chat_history": chat_history,
                "question": question,
            }
        )
    )
    rewritten = extract_text(response)
    return rewritten or question


# --------------------------------------------------
# OPTIONAL FASTAPI BACKEND INTEGRATION (DOCKER / API MODE)
# --------------------------------------------------

def get_api_base_url() -> str:
    """Read optional FastAPI backend base URL (e.g. http://rag-api:8000 in Docker)."""
    return os.getenv("RAG_API_BASE_URL", "").strip().rstrip("/")


def check_backend_status(base_url: str) -> Dict[str, Any]:
    """Probe backend /health and /ready endpoints without exposing secrets."""
    status_info: Dict[str, Any] = {
        "healthy": False,
        "ready": False,
        "detail": None,
    }
    try:
        health_resp = httpx.get(f"{base_url}/health", timeout=3.0)
        status_info["healthy"] = health_resp.status_code == 200
    except Exception as error:
        status_info["detail"] = f"Unreachable: {type(error).__name__}"
        return status_info

    try:
        ready_resp = httpx.get(f"{base_url}/ready", timeout=3.0)
        status_info["ready"] = ready_resp.status_code == 200
        if ready_resp.status_code != 200:
            body = ready_resp.json()
            status_info["detail"] = body.get("details") or f"HTTP {ready_resp.status_code}"
    except Exception as error:
        status_info["detail"] = f"Readiness error: {type(error).__name__}"

    return status_info


def call_backend_chat_api(
    base_url: str,
    question: str,
    top_k: int,
) -> Dict[str, Any]:
    """Send a conversational RAG request to the FastAPI backend service."""
    api_key = os.getenv("RAG_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "RAG_API_KEY is missing in environment. Required when calling the FastAPI backend."
        )

    history = [
        {"role": msg["role"], "content": msg["content"]}
        for msg in st.session_state.messages[:-1][-8:]
        if msg.get("role") in ("user", "assistant") and msg.get("content")
    ]

    response = httpx.post(
        f"{base_url}/api/v1/chat",
        headers={"X-API-Key": api_key},
        json={
            "question": question,
            "history": history,
            "top_k": top_k,
            "use_hybrid": True,
            "use_reranker": True,
        },
        timeout=60.0,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"Backend API returned HTTP {response.status_code}: {response.text[:300]}"
        )

    data = response.json()
    answer = data.get("answer", "")
    citations = data.get("source_citations") or []
    if citations and "Sources:" not in answer:
        answer = answer + "\n\nSources:\n" + "\n".join(f"- {c}" for c in citations)

    source_docs = [
        Document(
            page_content=src.get("snippet", ""),
            metadata={
                "source_file": src.get("document", "Unknown"),
                "page_number": src.get("page", 1),
                "page": max(0, int(src.get("page", 1)) - 1),
                "section": src.get("section", "N/A"),
                "rerank_score": src.get("rerank_score", "N/A"),
                "rrf_score": src.get("rrf_score", "N/A"),
                "dense_score": src.get("dense_score", "N/A"),
                "bm25_score": src.get("bm25_score", "N/A"),
            },
        )
        for src in data.get("sources") or []
    ]

    return {
        "answer": answer,
        "raw_answer": data.get("answer", ""),
        "sources": source_docs,
        "source_labels": citations,
        "standalone_question": data.get("standalone_question") or question,
    }


# --------------------------------------------------
# UNIFIED RAG ANSWER GENERATION WITH HYBRID RETRIEVAL
# --------------------------------------------------

def generate_conversational_answer(question: str, top_k: int = 3) -> Dict[str, Any]:
    """
    Contextualize follow-up query, run optimized hybrid + rerank retrieval,
    generate a grounded answer, and append formatted source citations.
    """
    chat_history = get_chat_history()
    standalone_question = contextualize_question(question, chat_history)

    retriever = get_retriever(
        k=top_k,
        collection_name=COLLECTION_NAME,
        use_hybrid=True,
        use_reranker=True,
    )
    documents = retriever.invoke(standalone_question)

    if not documents:
        return {
            "answer": "I don't have enough information in the provided documents.",
            "sources": [],
            "source_labels": [],
            "standalone_question": standalone_question,
        }

    context = "\n\n".join(doc.page_content for doc in documents)

    answer_prompt = ChatPromptTemplate.from_template(
        """
You are an enterprise AI assistant.

Answer the user's latest question using only
the retrieved document context.

Conversation History:
{chat_history}

Retrieved Context:
{context}

Latest User Question:
{question}

Standalone Question Used for Retrieval:
{standalone_question}

Instructions:
- Answer only using the retrieved context.
- Use conversation history to understand references.
- Do not treat conversation history as factual evidence.
- Do not invent facts.
- If the context does not contain the answer, say:
  "I don't have enough information in the provided documents."
- Give a concise and clear answer.

Answer:
"""
    )

    response = llm.invoke(
        answer_prompt.invoke(
            {
                "chat_history": chat_history,
                "context": context,
                "question": question,
                "standalone_question": standalone_question,
            }
        )
    )
    raw_answer = extract_text(response)
    source_labels = format_sources(documents, include_section=True)

    answer_with_citations = raw_answer
    if source_labels:
        answer_with_citations += "\n\nSources:\n" + "\n".join(
            f"- {label}" for label in source_labels
        )

    return {
        "answer": answer_with_citations,
        "raw_answer": raw_answer,
        "sources": documents,
        "source_labels": source_labels,
        "standalone_question": standalone_question,
    }


# --------------------------------------------------
# SESSION STATE
# --------------------------------------------------

if "messages" not in st.session_state:
    st.session_state.messages = []

# --------------------------------------------------
# SIDEBAR
# --------------------------------------------------

with st.sidebar:
    st.header("📄 Upload Multiple PDFs")
    uploaded_files = st.file_uploader(
        "Choose PDF files",
        type=["pdf"],
        accept_multiple_files=True,
    )

    top_k = st.slider("Retrieved chunks (top-k)", min_value=1, max_value=8, value=3)

    if st.button("Process Documents", use_container_width=True):
        if not uploaded_files:
            st.warning("Please upload at least one PDF.")
        else:
            total_added = 0
            total_skipped = 0
            with st.spinner("Processing PDFs with section-aware chunking & deduplication..."):
                try:
                    for uploaded_file in uploaded_files:
                        outcome = ingest_uploaded_pdf(uploaded_file)
                        total_added += outcome["added"]
                        total_skipped += outcome["skipped"]

                    st.success("Documents processed successfully!")
                    st.write(
                        f"Added: **{total_added}** new chunk(s) | "
                        f"Skipped: **{total_skipped}** duplicate(s)"
                    )
                except Exception as error:
                    st.error(f"Processing failed: {error}")

    st.divider()
    st.subheader("Knowledge Base")
    st.caption(f"Shared collection: `{COLLECTION_NAME}`")
    if Path(CHROMA_PATH).exists():
        try:
            stats = get_collection_stats(
                collection_name=COLLECTION_NAME,
                persist_directory=CHROMA_PATH,
            )
            st.write(
                f"Chunks: **{stats['unique_chunks']}** unique "
                f"({stats['duplicate_chunks']} duplicates)"
            )
            if stats["sources"]:
                st.write("Indexed PDFs:")
                for src in stats["sources"]:
                    st.caption(f"- {src}")
        except Exception as error:
            st.caption(f"Stats unavailable: {error}")
    else:
        st.caption("No persistent index created yet.")

    st.divider()
    st.subheader("Backend API")
    api_base_url = get_api_base_url()
    use_api_backend = False
    if api_base_url:
        st.caption(f"Endpoint: `{api_base_url}`")
        backend_status = check_backend_status(api_base_url)
        if backend_status["healthy"] and backend_status["ready"]:
            st.success("API: Healthy & Ready")
        elif backend_status["healthy"]:
            st.warning(f"API: Healthy, Not Ready ({backend_status['detail'] or 'check /ready'})")
        else:
            st.error(f"API: Offline ({backend_status['detail'] or 'unreachable'})")
        use_api_backend = st.checkbox(
            "Route chat via FastAPI backend",
            value=backend_status["healthy"] and backend_status["ready"],
            key="use_api_backend",
        )
    else:
        st.caption("Local pipeline mode (set `RAG_API_BASE_URL` to connect via API).")

    st.divider()
    st.subheader("Conversation")
    st.write(f"Messages: {len(st.session_state.messages)}")

    if st.button("Clear Conversation", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

# --------------------------------------------------
# CHAT INTERFACE
# --------------------------------------------------

st.subheader("💬 Ask Questions")

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])

question = st.chat_input("Ask a question or follow-up...")

if question:
    st.session_state.messages.append({"role": "user", "content": question})

    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        with st.spinner("Understanding conversation and running hybrid retrieval..."):
            try:
                if use_api_backend and api_base_url:
                    result = call_backend_chat_api(
                        base_url=api_base_url,
                        question=question,
                        top_k=top_k,
                    )
                else:
                    result = generate_conversational_answer(question, top_k=top_k)
                answer = result["answer"]
                st.markdown(answer)

                with st.expander("View Retrieved Sources & Ranking Scores"):
                    st.write(
                        "Standalone query:",
                        result["standalone_question"],
                    )
                    for index, source in enumerate(result["sources"], start=1):
                        meta = source.metadata or {}
                        filename = meta.get(
                            "source_file",
                            os.path.basename(str(meta.get("source", "Unknown"))),
                        )
                        page_display = meta.get(
                            "page_number", int(meta.get("page", 0)) + 1
                        )
                        section = meta.get("section", "N/A")
                        st.markdown(
                            f"**Source {index}: {section}**  "
                            f"(`{filename}`, Page {page_display})"
                        )
                        st.caption(
                            f"Rerank: {meta.get('rerank_score', 'N/A')} | "
                            f"RRF: {meta.get('rrf_score', 'N/A')} | "
                            f"Dense: {meta.get('dense_score', 'N/A')} | "
                            f"BM25: {meta.get('bm25_score', 'N/A')}"
                        )
                        st.write(source.page_content)
            except Exception as error:
                answer = f"An error occurred: {error}"
                st.error(answer)

    st.session_state.messages.append({"role": "assistant", "content": answer})


# --------------------------------------------------
# PRODUCTION OBSERVABILITY DASHBOARD (MODULE 19)
# --------------------------------------------------

def _format_ms(value: Optional[float]) -> str:
    """Format a nullable millisecond latency metric for display."""
    return f"{value:.1f} ms" if value is not None else "N/A"


def render_observability_dashboard() -> None:
    """Render the Production Observability Dashboard reusing Module 19 services."""
    st.divider()
    header_col, refresh_col = st.columns([5, 1])
    with header_col:
        st.header("📊 Production Observability Dashboard")
        st.caption(
            "Live SQLite telemetry for RAG API requests, latencies, tokens, costs, and traces."
        )
    with refresh_col:
        st.write("")
        if st.button("🔄 Refresh Dashboard", key="refresh_obs_dashboard", use_container_width=True):
            st.rerun()

    obs_settings = get_observability_settings()
    obs_db_path = obs_settings.db_path

    if not obs_db_path.exists():
        st.info(
            f"No observability database found yet at `{obs_db_path}`. "
            "Send requests to the FastAPI backend (`uvicorn src.api:app`) to populate live telemetry."
        )
        return

    try:
        obs_db = ObservabilityDB(obs_db_path)
        summary = obs_db.get_summary_stats()
        timeseries = obs_db.get_requests_timeseries()
        error_dist = obs_db.get_error_distribution()
        retrieval_perf = obs_db.get_retrieval_performance()
        recent_traces = obs_db.get_recent_traces(limit=25)
    except sqlite3.Error as error:
        st.warning(f"Observability database could not be read: {error}")
        return
    except Exception as error:
        st.warning(f"Unable to load observability telemetry: {error}")
        return

    if summary["total_requests"] == 0:
        st.info(
            "Observability database is connected, but no RAG API requests have been recorded yet."
        )
        return

    # 1. Request & Latency KPI cards (Total, Avg, P50, P95, P99)
    st.subheader("Request & Latency Overview")
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Total RAG Requests", summary["total_requests"])
    m2.metric("Average Latency", _format_ms(summary["avg_latency_ms"]))
    m3.metric("P50 Latency", _format_ms(summary["p50_latency_ms"]))
    m4.metric("P95 Latency", _format_ms(summary["p95_latency_ms"]))
    m5.metric("P99 Latency", _format_ms(summary["p99_latency_ms"]))

    # 2. Status, Error Rate, Token Usage & Cost KPI cards
    st.subheader("Status, Tokens & Estimated Cost")
    s1, s2, s3, s4, s5 = st.columns(5)
    s1.metric("Successful Requests", summary["successful_requests"])
    s2.metric(
        "Failed Requests",
        summary["failed_requests"],
        delta=f"Error rate: {summary['error_rate'] * 100:.2f}%",
        delta_color="off",
    )
    s3.metric("Input Tokens", f"{summary['total_input_tokens']:,}")
    s4.metric("Output Tokens", f"{summary['total_output_tokens']:,}")
    total_cost = summary["total_cost_usd"]
    if total_cost is not None:
        s5.metric("Estimated API Cost", f"${total_cost:.6f}")
    else:
        s5.metric("Estimated API Cost", "Pricing not configured.")

    st.caption(
        f"Total Tokens: {summary['total_tokens']:,} "
        f"(actual records: {summary['actual_token_records']}, "
        f"estimated records: {summary['estimated_token_records']}) | "
        f"Requests/min (last 60s): {summary['requests_per_minute']}"
    )

    # 3. Visualizations using Streamlit charts
    chart_left, chart_right = st.columns(2)
    with chart_left:
        st.write("**Requests & Errors Over Time**")
        if timeseries:
            ts_df = pd.DataFrame(timeseries).set_index("time_bucket")
            st.bar_chart(ts_df[["requests", "errors"]], height=260)
        else:
            st.caption("No time-series data available yet.")

    with chart_right:
        st.write("**Average Latency Over Time (ms)**")
        if timeseries:
            ts_df = pd.DataFrame(timeseries).set_index("time_bucket")
            st.line_chart(ts_df[["avg_latency_ms"]], height=260)
        else:
            st.caption("No latency time-series data available yet.")

    perf_col, err_col = st.columns(2)
    with perf_col:
        st.write("**Pipeline Stage Latency (avg ms)**")
        stage_rows = [
            {"Stage": label, "Avg ms": retrieval_perf.get(key)}
            for key, label in [
                ("avg_retrieval_ms", "Hybrid Retrieval"),
                ("avg_reranking_ms", "Reranking"),
                ("avg_context_ms", "Context Build"),
                ("avg_llm_ms", "LLM Generation"),
                ("avg_total_ms", "Total"),
            ]
            if retrieval_perf.get(key) is not None
        ]
        if stage_rows:
            st.bar_chart(pd.DataFrame(stage_rows).set_index("Stage"), height=240)
        else:
            st.caption("No stage timing metrics recorded yet.")

    with err_col:
        st.write("**Error Distribution**")
        if error_dist:
            err_df = pd.DataFrame(error_dist).set_index("error_category")
            st.bar_chart(err_df, height=240)
        else:
            st.caption("No errors recorded.")

    # 4. Recent request traces & span drill-down
    st.subheader("Recent Request Traces")
    if recent_traces:
        st.dataframe(
            pd.DataFrame(recent_traces),
            use_container_width=True,
            hide_index=True,
        )

        trace_labels = [
            f"{row['request_id']} | {row['method']} {row['endpoint']} "
            f"({row['status_code']}, {row['total_latency_ms']:.1f}ms)"
            for row in recent_traces
        ]
        selected_idx = st.selectbox(
            "Inspect spans for request",
            options=list(range(len(recent_traces))),
            format_func=lambda idx: trace_labels[idx],
            key="app_obs_trace_select",
        )
        selected_req_id = recent_traces[selected_idx]["request_id"]
        try:
            spans = obs_db.get_spans_for_request(selected_req_id)
        except sqlite3.Error as error:
            spans = []
            st.warning(f"Unable to read trace spans: {error}")

        if spans:
            st.dataframe(
                pd.DataFrame(spans),
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.caption("No spans recorded for this request.")
    else:
        st.caption("No recent request traces available.")


render_observability_dashboard()
