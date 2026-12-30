"""
Module 42: GraphRAG — Community Detection, Summaries, Global & Local Search.

Extends Module 41 (`KnowledgeGraphStore`) with:
- Greedy modularity community detection via NetworkX
- Community summary generation
- Local search (entity neighborhood) & Global search (across community summaries)
- Benchmark comparison helper: Standard RAG vs. Knowledge Graph RAG vs. GraphRAG
"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence

import networkx as nx
from langchain_core.documents import Document

from src.knowledge_graph_rag import KnowledgeGraphStore
from src.retriever import tokenize


class GraphRAGIndex:
    """Hierarchical community-indexed GraphRAG built on NetworkX."""

    def __init__(self, kg_store: KnowledgeGraphStore) -> None:
        self.kg_store = kg_store
        self.communities: List[Dict[str, Any]] = []

    def detect_communities(self) -> List[Dict[str, Any]]:
        undirected = nx.Graph(self.kg_store.graph.to_undirected())
        if undirected.number_of_nodes() == 0:
            self.communities = []
            return []

        if undirected.number_of_edges() == 0:
            raw_comms = [{n} for n in undirected.nodes]
        else:
            raw_comms = list(nx.algorithms.community.greedy_modularity_communities(undirected))

        self.communities = []
        for idx, nodes in enumerate(raw_comms, start=1):
            node_list = sorted(str(n) for n in nodes)
            summary = f"Community {idx} groups related entities: {', '.join(node_list[:8])}."
            self.communities.append({"community_id": idx, "nodes": node_list, "summary": summary})
        return self.communities

    def local_search(self, query: str, hops: int = 1) -> Dict[str, Any]:
        sub = self.kg_store.retrieve_subgraph(query, hops=hops)
        return {"mode": "local", **sub}

    def global_search(self, query: str, top_k: int = 3) -> Dict[str, Any]:
        if not self.communities:
            self.detect_communities()
        q_tokens = set(tokenize(query, remove_stopwords=True))
        scored: List[tuple[float, Dict[str, Any]]] = []
        for comm in self.communities:
            c_tokens = set(tokenize(comm["summary"], remove_stopwords=True))
            overlap = len(q_tokens & c_tokens) / max(1, len(q_tokens)) if q_tokens else 0.0
            scored.append((overlap, comm))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        top = [comm for _, comm in scored[:top_k]]
        return {
            "mode": "global",
            "communities": top,
            "context": "\n".join(c["summary"] for c in top),
        }


def compare_rag_paradigms(
    query: str,
    standard_docs: Sequence[Document],
    kg_store: KnowledgeGraphStore,
    graph_rag: GraphRAGIndex,
) -> Dict[str, Any]:
    """Compare retrieved context coverage across Standard RAG, KG-RAG, and GraphRAG."""
    std_ctx = "\n".join(d.page_content for d in standard_docs)
    kg_ctx = kg_store.retrieve_subgraph(query)["context"]
    gr_ctx = graph_rag.global_search(query)["context"]
    return {
        "query": query,
        "standard_rag_chars": len(std_ctx),
        "knowledge_graph_rag_chars": len(kg_ctx),
        "graph_rag_chars": len(gr_ctx),
        "standard_rag_chunks": len(standard_docs),
        "graph_rag_communities": len(graph_rag.communities),
    }
