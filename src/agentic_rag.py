"""
Module 31: Agentic RAG Workflow Powered by LangGraph.

Graph stages:
  analyze_query -> plan_retrieval -> execute_retrieval -> generate_answer ->
  verify_answer --(retry if ungrounded & attempts < max_iterations)--> plan_retrieval
                --(approved / hitl pause / max reached)--> END

Features:
- Real `langgraph.graph.StateGraph` orchestration
- Conditional routing & bounded retry/refinement loop
- `MemorySaver` checkpointing keyed by `thread_id`
- Optional human-in-the-loop pause before returning low-confidence answers
- Full execution trace and error recovery
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, List, Optional, TypedDict

from langchain_core.documents import Document
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from src.advanced_evaluation import compute_faithfulness_lexical
from src.advanced_rag import detect_query_intent, rewrite_query, select_retrieval_strategy

logger = logging.getLogger(__name__)


class AgenticRAGState(TypedDict, total=False):
    question: str
    rewritten_query: str
    intent: str
    strategy: str
    k: int
    documents: List[Document]
    answer: str
    grounding_score: float
    verified: bool
    iteration: int
    max_iterations: int
    require_human_review: bool
    human_review_triggered: bool
    trace: List[Dict[str, Any]]
    error: Optional[str]


def build_agentic_rag_graph(
    *,
    retrieve_fn: Callable[[str, int, str], List[Document]],
    generate_fn: Callable[[str, List[Document]], str],
    checkpointer: Optional[Any] = None,
    min_grounding_score: float = 0.4,
) -> Any:
    """Compile a LangGraph Agentic RAG workflow with injectable retrieval & LLM functions."""

    def _trace(state: AgenticRAGState, node: str, started: float, detail: str = "") -> List[Dict[str, Any]]:
        entries = list(state.get("trace") or [])
        entries.append(
            {
                "node": node,
                "iteration": state.get("iteration", 0),
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "detail": detail,
            }
        )
        return entries

    def analyze_query(state: AgenticRAGState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        rewritten = rewrite_query(state["question"])
        intent = detect_query_intent(rewritten)
        return {
            "rewritten_query": rewritten,
            "intent": intent,
            "iteration": state.get("iteration", 0),
            "trace": _trace(state, "analyze_query", t0, f"intent={intent}"),
        }

    def plan_retrieval(state: AgenticRAGState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        iteration = state.get("iteration", 0) + 1
        strategy = select_retrieval_strategy(state.get("intent", "factual"))
        k = state.get("k", 3) + (1 if iteration > 1 else 0)
        return {
            "iteration": iteration,
            "strategy": strategy,
            "k": k,
            "trace": _trace(state, "plan_retrieval", t0, f"strategy={strategy}, k={k}"),
        }

    def execute_retrieval(state: AgenticRAGState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            docs = retrieve_fn(
                state.get("rewritten_query") or state["question"],
                state.get("k", 3),
                state.get("strategy", "standard"),
            )
            return {
                "documents": docs,
                "error": None,
                "trace": _trace(state, "execute_retrieval", t0, f"docs={len(docs)}"),
            }
        except Exception as exc:
            logger.warning("Agentic retrieval error: %s", exc)
            return {
                "documents": [],
                "error": str(exc),
                "trace": _trace(state, "execute_retrieval", t0, f"error={type(exc).__name__}"),
            }

    def generate_answer(state: AgenticRAGState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        docs = state.get("documents") or []
        if not docs:
            answer = "I don't have enough information in the provided documents."
            return {
                "answer": answer,
                "trace": _trace(state, "generate_answer", t0, "no_docs_fallback"),
            }
        try:
            answer = generate_fn(state["question"], docs)
            return {
                "answer": answer,
                "error": None,
                "trace": _trace(state, "generate_answer", t0, f"chars={len(answer)}"),
            }
        except Exception as exc:
            logger.warning("Agentic generation error: %s", exc)
            return {
                "answer": "I encountered an error while generating the answer.",
                "error": str(exc),
                "trace": _trace(state, "generate_answer", t0, f"error={type(exc).__name__}"),
            }

    def verify_answer(state: AgenticRAGState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        docs = state.get("documents") or []
        answer = state.get("answer", "")
        contexts = [doc.page_content for doc in docs]
        score = compute_faithfulness_lexical(answer, contexts) if contexts else 0.0
        verified = bool(score >= min_grounding_score and not state.get("error"))
        human_pause = bool(state.get("require_human_review") and not verified)
        return {
            "grounding_score": score,
            "verified": verified,
            "human_review_triggered": human_pause,
            "trace": _trace(
                state,
                "verify_answer",
                t0,
                f"grounding={score:.3f}, verified={verified}",
            ),
        }

    def route_after_verify(state: AgenticRAGState) -> str:
        if state.get("verified"):
            return "done"
        if state.get("human_review_triggered"):
            return "done"
        if state.get("iteration", 1) < state.get("max_iterations", 2):
            return "retry"
        return "done"

    graph = StateGraph(AgenticRAGState)
    graph.add_node("analyze_query", analyze_query)
    graph.add_node("plan_retrieval", plan_retrieval)
    graph.add_node("execute_retrieval", execute_retrieval)
    graph.add_node("generate_answer", generate_answer)
    graph.add_node("verify_answer", verify_answer)

    graph.add_edge(START, "analyze_query")
    graph.add_edge("analyze_query", "plan_retrieval")
    graph.add_edge("plan_retrieval", "execute_retrieval")
    graph.add_edge("execute_retrieval", "generate_answer")
    graph.add_edge("generate_answer", "verify_answer")
    graph.add_conditional_edges(
        "verify_answer",
        route_after_verify,
        {"retry": "plan_retrieval", "done": END},
    )

    return graph.compile(checkpointer=checkpointer or MemorySaver())


def run_agentic_rag(
    question: str,
    *,
    retrieve_fn: Callable[[str, int, str], List[Document]],
    generate_fn: Callable[[str, List[Document]], str],
    max_iterations: int = 2,
    k: int = 3,
    thread_id: str = "default",
    require_human_review: bool = False,
) -> AgenticRAGState:
    compiled = build_agentic_rag_graph(retrieve_fn=retrieve_fn, generate_fn=generate_fn)
    initial_state: AgenticRAGState = {
        "question": question,
        "k": k,
        "iteration": 0,
        "max_iterations": max(1, max_iterations),
        "require_human_review": require_human_review,
        "trace": [],
    }
    return compiled.invoke(initial_state, config={"configurable": {"thread_id": thread_id}})
