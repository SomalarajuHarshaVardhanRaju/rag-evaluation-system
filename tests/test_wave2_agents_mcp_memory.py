"""Offline pytest suite for Wave 2 (Modules 31-34)."""

from __future__ import annotations

from pathlib import Path

from langchain_core.documents import Document

from src.agentic_rag import run_agentic_rag
from src.mcp_server import MCPClient, create_default_rag_mcp_server
from src.memory_system import MemoryManager
from src.multi_agent import run_multi_agent_workflow


def test_module_31_agentic_rag_langgraph() -> None:
    docs = [Document(page_content="Employees receive 20 paid annual leave days.", metadata={"source_file": "h.pdf"})]
    state = run_agentic_rag(
        "How many annual leave days?",
        retrieve_fn=lambda q, k, s: docs,
        generate_fn=lambda q, d: "Employees receive 20 paid annual leave days.",
        max_iterations=2,
        thread_id="t-31",
    )
    assert state["verified"] is True
    assert state["iteration"] == 1
    assert len(state["trace"]) >= 5


def test_module_32_mcp_server_and_rbac() -> None:
    server = create_default_rag_mcp_server(
        search_fn=lambda q, k: [{"content": "20 leave days", "metadata": {"page": 1}}],
        rag_fn=lambda q: "Employees get 20 leave days.",
    )
    user_client = MCPClient(server, role="user")
    ro_client = MCPClient(server, role="readonly")

    tools = user_client.discover_tools()
    assert len(tools) == 5
    ro_tools = {t["name"] for t in ro_client.discover_tools()}
    assert "run_rag_pipeline" not in ro_tools

    # Readonly cannot run RAG pipeline
    denied = ro_client.call_tool("run_rag_pipeline", {"question": "leave?"})
    assert "error" in denied and denied["error"]["code"] == -32003

    # User can evaluate and run RAG
    ok = user_client.call_tool("run_rag_pipeline", {"question": "leave?"})
    assert "20 leave days" in ok["result"]["content"]["answer"]

    health = ro_client.call_tool("get_system_health", {})
    assert health["result"]["content"]["status"] == "ok"


def test_module_33_multi_agent_orchestration() -> None:
    docs = [Document(page_content="Remote work is allowed 2 days per week.", metadata={"source_file": "handbook.pdf"})]
    result = run_multi_agent_workflow(
        "What is the remote work policy?",
        retrieve_fn=lambda q, k: docs,
        synthesize_fn=lambda q, d: "Remote work is allowed 2 days per week.",
    )
    assert result["evaluation"]["passed"] is True
    assert "Sources: handbook.pdf" in result["final_answer"]
    assert set(result["agent_timings_ms"].keys()) == {
        "planner", "research", "retrieval", "analysis", "evaluator", "response"
    }


def test_module_34_memory_system_isolation_and_ttl(tmp_path: Path) -> None:
    mem = MemoryManager(tmp_path / "memory.db")
    mem.add_message(tenant_id="tenant-a", session_id="s1", role="user", content="My annual leave balance is 15 days.")
    mem.add_message(tenant_id="tenant-b", session_id="s1", role="user", content="Tenant B confidential payroll secret.")

    a_hits = mem.retrieve_relevant_memories(tenant_id="tenant-a", session_id="s1", query="confidential payroll")
    assert a_hits == []  # Zero cross-tenant leakage

    a_own = mem.retrieve_relevant_memories(tenant_id="tenant-a", session_id="s1", query="annual leave")
    assert len(a_own) == 1

    # Expired TTL entry purged cleanly
    mem.add_message(tenant_id="tenant-a", session_id="s1", role="user", content="old note", ttl_hours=-1)
    assert mem.purge_expired() == 1
    assert mem.compress_and_summarize(tenant_id="tenant-a", session_id="s1")
    assert mem.delete_session(tenant_id="tenant-a", session_id="s1") >= 1
