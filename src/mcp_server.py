"""
Module 32: Model Context Protocol (MCP) Server & Client Implementation.

Pure-Python JSON-RPC 2.0 MCP-compatible tool registry, discovery, validation,
permission control (RBAC), audit logging, and safe RAG tools:
- search_knowledge_base
- retrieve_document
- evaluate_answer
- run_rag_pipeline
- get_system_health
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

from src.advanced_evaluation import compute_faithfulness_lexical, compute_token_f1

logger = logging.getLogger(__name__)


@dataclass
class MCPTool:
    name: str
    description: str
    input_schema: Dict[str, Any]
    required_roles: Set[str]
    handler: Callable[[Dict[str, Any]], Any]


@dataclass
class MCPExecutionLog:
    tool_name: str
    role: str
    status: str
    duration_ms: float
    error: Optional[str] = None


class MCPServer:
    """In-process MCP-compatible JSON-RPC 2.0 tool server with RBAC & validation."""

    def __init__(self, server_name: str = "rag-evaluation-mcp") -> None:
        self.server_name = server_name
        self._tools: Dict[str, MCPTool] = {}
        self.audit_logs: List[MCPExecutionLog] = []

    def register_tool(self, tool: MCPTool) -> None:
        self._tools[tool.name] = tool

    def list_tools(self, role: str = "user") -> List[Dict[str, Any]]:
        allowed = []
        for tool in self._tools.values():
            if role in tool.required_roles or "admin" in role:
                allowed.append(
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "inputSchema": tool.input_schema,
                    }
                )
        return allowed

    def _validate_args(self, tool: MCPTool, arguments: Dict[str, Any]) -> None:
        required = tool.input_schema.get("required", [])
        for key in required:
            if key not in arguments or arguments[key] in (None, ""):
                raise ValueError(f"Missing required argument '{key}' for tool '{tool.name}'.")

    def handle_jsonrpc(self, request: Dict[str, Any], *, role: str = "user") -> Dict[str, Any]:
        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.list_tools(role=role)}}

        if method == "tools/call":
            tool_name = params.get("name", "")
            arguments = params.get("arguments") or {}
            tool = self._tools.get(tool_name)
            if tool is None:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
                }

            if role not in tool.required_roles and role != "admin":
                self.audit_logs.append(MCPExecutionLog(tool_name, role, "DENIED", 0.0, "Forbidden"))
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32003, "message": f"Role '{role}' is not permitted to invoke '{tool_name}'."},
                }

            t0 = time.perf_counter()
            try:
                self._validate_args(tool, arguments)
                result = tool.handler(arguments)
                dur = round((time.perf_counter() - t0) * 1000.0, 2)
                self.audit_logs.append(MCPExecutionLog(tool_name, role, "OK", dur))
                return {"jsonrpc": "2.0", "id": req_id, "result": {"content": result}}
            except Exception as exc:
                dur = round((time.perf_counter() - t0) * 1000.0, 2)
                self.audit_logs.append(MCPExecutionLog(tool_name, role, "ERROR", dur, type(exc).__name__))
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": str(exc)},
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": f"Unsupported MCP method: {method}"},
        }


class MCPClient:
    """Thin client wrapper calling an MCPServer via JSON-RPC 2.0 payloads."""

    def __init__(self, server: MCPServer, role: str = "user") -> None:
        self.server = server
        self.role = role
        self._seq = 0

    def _next_id(self) -> int:
        self._seq += 1
        return self._seq

    def discover_tools(self) -> List[Dict[str, Any]]:
        resp = self.server.handle_jsonrpc(
            {"jsonrpc": "2.0", "id": self._next_id(), "method": "tools/list"},
            role=self.role,
        )
        return resp.get("result", {}).get("tools", [])

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        return self.server.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            role=self.role,
        )


def create_default_rag_mcp_server(
    *,
    search_fn: Optional[Callable[[str, int], List[Dict[str, Any]]]] = None,
    rag_fn: Optional[Callable[[str], str]] = None,
    health_fn: Optional[Callable[[], Dict[str, Any]]] = None,
) -> MCPServer:
    """Register the 5 standard safe RAG tools on a new MCPServer."""
    server = MCPServer()

    def _search(args: Dict[str, Any]) -> List[Dict[str, Any]]:
        query = str(args["query"])
        top_k = int(args.get("top_k", 3))
        if search_fn:
            return search_fn(query, top_k)
        from src.retriever import get_retriever

        docs = get_retriever(k=top_k).invoke(query)
        return [{"content": d.page_content, "metadata": d.metadata} for d in docs]

    def _retrieve_doc(args: Dict[str, Any]) -> Dict[str, Any]:
        doc_id = str(args["doc_id"])
        hits = _search({"query": doc_id, "top_k": 1})
        return hits[0] if hits else {"content": "", "metadata": {}}

    def _evaluate(args: Dict[str, Any]) -> Dict[str, float]:
        answer = str(args["answer"])
        ground_truth = str(args["ground_truth"])
        contexts = args.get("contexts") or []
        return {
            "answer_correctness_f1": compute_token_f1(answer, ground_truth),
            "faithfulness_lexical": compute_faithfulness_lexical(answer, contexts),
        }

    def _run_rag(args: Dict[str, Any]) -> Dict[str, str]:
        question = str(args["question"])
        if rag_fn:
            return {"answer": rag_fn(question)}
        from src.rag_pipeline import generate_answer

        return {"answer": generate_answer(question)}

    def _health(_: Dict[str, Any]) -> Dict[str, Any]:
        return health_fn() if health_fn else {"status": "ok", "service": "rag-evaluation-mcp"}

    server.register_tool(
        MCPTool(
            name="search_knowledge_base",
            description="Search indexed documents using hybrid retrieval.",
            input_schema={"type": "object", "properties": {"query": {"type": "string"}, "top_k": {"type": "integer"}}, "required": ["query"]},
            required_roles={"readonly", "user", "admin"},
            handler=_search,
        )
    )
    server.register_tool(
        MCPTool(
            name="retrieve_document",
            description="Retrieve a specific document chunk by query or identifier.",
            input_schema={"type": "object", "properties": {"doc_id": {"type": "string"}}, "required": ["doc_id"]},
            required_roles={"readonly", "user", "admin"},
            handler=_retrieve_doc,
        )
    )
    server.register_tool(
        MCPTool(
            name="evaluate_answer",
            description="Compute lexical faithfulness and answer correctness F1.",
            input_schema={"type": "object", "properties": {"answer": {"type": "string"}, "ground_truth": {"type": "string"}, "contexts": {"type": "array"}}, "required": ["answer", "ground_truth"]},
            required_roles={"user", "admin"},
            handler=_evaluate,
        )
    )
    server.register_tool(
        MCPTool(
            name="run_rag_pipeline",
            description="Execute the full RAG pipeline for a user question.",
            input_schema={"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
            required_roles={"user", "admin"},
            handler=_run_rag,
        )
    )
    server.register_tool(
        MCPTool(
            name="get_system_health",
            description="Check RAG system health status.",
            input_schema={"type": "object", "properties": {}, "required": []},
            required_roles={"readonly", "user", "admin"},
            handler=_health,
        )
    )
    return server
