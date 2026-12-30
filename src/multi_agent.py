"""
Module 33: Multi-Agent Orchestration System (LangGraph).

Coordinates 6 specialized agents sharing a typed state graph:
1. Planner Agent    -> builds execution plan
2. Research Agent   -> expands sub-queries & research terms
3. Retrieval Agent  -> fetches relevant document chunks
4. Analysis Agent   -> synthesizes structured findings from evidence
5. Evaluator Agent  -> verifies grounding & completeness
6. Response Agent   -> formats final cited answer
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, TypedDict

from langchain_core.documents import Document
from langgraph.graph import END, START, StateGraph

from src.advanced_evaluation import compute_faithfulness_lexical
from src.advanced_rag import decompose_query, generate_multi_queries


class MultiAgentState(TypedDict, total=False):
    question: str
    plan: List[str]
    research_queries: List[str]
    retrieved_docs: List[Document]
    analysis_notes: str
    evaluation: Dict[str, Any]
    final_answer: str
    messages: List[Dict[str, str]]
    agent_timings_ms: Dict[str, float]
    retry_count: int
    max_retries: int


def run_multi_agent_workflow(
    question: str,
    *,
    retrieve_fn: Callable[[str, int], List[Document]],
    synthesize_fn: Optional[Callable[[str, List[Document]], str]] = None,
    max_retries: int = 1,
) -> MultiAgentState:
    """Execute the 6-agent LangGraph workflow end-to-end."""

    def _record(state: MultiAgentState, agent: str, started: float, note: str) -> Dict[str, Any]:
        timings = dict(state.get("agent_timings_ms") or {})
        timings[agent] = round((time.perf_counter() - started) * 1000.0, 2)
        msgs = list(state.get("messages") or [])
        msgs.append({"agent": agent, "content": note})
        return {"agent_timings_ms": timings, "messages": msgs}

    def planner_agent(state: MultiAgentState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        sub_tasks = decompose_query(state["question"])
        return {
            "plan": sub_tasks,
            **_record(state, "planner", t0, f"Planned {len(sub_tasks)} sub-task(s)."),
        }

    def research_agent(state: MultiAgentState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        queries: List[str] = []
        for task in state.get("plan") or [state["question"]]:
            queries.extend(generate_multi_queries(task, max_variants=2))
        deduped = list(dict.fromkeys(queries))
        return {
            "research_queries": deduped,
            **_record(state, "research", t0, f"Generated {len(deduped)} research query variant(s)."),
        }

    def retrieval_agent(state: MultiAgentState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        docs: List[Document] = []
        seen: set[str] = set()
        for q in state.get("research_queries") or [state["question"]]:
            for doc in retrieve_fn(q, 3):
                key = doc.page_content.strip()
                if key not in seen:
                    seen.add(key)
                    docs.append(doc)
        return {
            "retrieved_docs": docs,
            **_record(state, "retrieval", t0, f"Retrieved {len(docs)} unique chunk(s)."),
        }

    def analysis_agent(state: MultiAgentState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        docs = state.get("retrieved_docs") or []
        if not docs:
            notes = "No supporting documents found."
        elif synthesize_fn is not None:
            notes = synthesize_fn(state["question"], docs)
        else:
            notes = "\n".join(doc.page_content.strip() for doc in docs[:3])
        return {
            "analysis_notes": notes,
            **_record(state, "analysis", t0, f"Synthesized {len(notes)} chars of findings."),
        }

    def evaluator_agent(state: MultiAgentState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        docs = state.get("retrieved_docs") or []
        notes = state.get("analysis_notes", "")
        contexts = [d.page_content for d in docs]
        grounding = compute_faithfulness_lexical(notes, contexts) if contexts else 0.0
        passed = bool(docs and grounding >= 0.35)
        retries = state.get("retry_count", 0) + (0 if passed else 1)
        return {
            "evaluation": {"grounding_score": grounding, "passed": passed},
            "retry_count": retries,
            **_record(state, "evaluator", t0, f"grounding={grounding:.3f}, passed={passed}"),
        }

    def response_agent(state: MultiAgentState) -> Dict[str, Any]:
        t0 = time.perf_counter()
        docs = state.get("retrieved_docs") or []
        answer = state.get("analysis_notes") or "I don't have enough information in the provided documents."
        sources = sorted({str((d.metadata or {}).get("source_file") or (d.metadata or {}).get("source") or "document") for d in docs})
        if sources and docs:
            answer = f"{answer}\n\nSources: {', '.join(sources)}"
        return {
            "final_answer": answer,
            **_record(state, "response", t0, "Prepared final response."),
        }

    def route_eval(state: MultiAgentState) -> str:
        ev = state.get("evaluation") or {}
        if ev.get("passed"):
            return "respond"
        if state.get("retry_count", 0) <= state.get("max_retries", 1) and not state.get("retrieved_docs"):
            return "retry"
        return "respond"

    graph = StateGraph(MultiAgentState)
    graph.add_node("planner", planner_agent)
    graph.add_node("research", research_agent)
    graph.add_node("retrieval", retrieval_agent)
    graph.add_node("analysis", analysis_agent)
    graph.add_node("evaluator", evaluator_agent)
    graph.add_node("response", response_agent)

    graph.add_edge(START, "planner")
    graph.add_edge("planner", "research")
    graph.add_edge("research", "retrieval")
    graph.add_edge("retrieval", "analysis")
    graph.add_edge("analysis", "evaluator")
    graph.add_conditional_edges("evaluator", route_eval, {"retry": "retrieval", "respond": "response"})
    graph.add_edge("response", END)

    compiled = graph.compile()
    return compiled.invoke(
        {
            "question": question,
            "messages": [],
            "agent_timings_ms": {},
            "retry_count": 0,
            "max_retries": max_retries,
        }
    )
