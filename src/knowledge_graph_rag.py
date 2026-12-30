"""
Module 41: Knowledge Graph RAG powered by NetworkX.

Features:
- Deterministic entity & relationship extraction (policy, rule, value, role)
- Entity normalization / resolution
- Persistent JSON graph export/import
- Multi-hop subgraph retrieval & context generation
- Visualization node/edge payload
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import networkx as nx
from langchain_core.documents import Document

from src.retriever import tokenize

_NUMBER_UNIT_RE = re.compile(
    r"\b(\d+(?:,\d+)?)\s*(days?|months?|hours?|weeks?|per\s+year|per\s+week)\b",
    re.IGNORECASE,
)
_CURRENCY_RE = re.compile(r"(₹\s?\d+(?:,\d+)?)")


def normalize_entity(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


def extract_entities_and_relations(doc: Document) -> Tuple[List[str], List[Tuple[str, str, str]]]:
    """Extract policy entities, numeric values, currency limits, and relations."""
    text = doc.page_content or ""
    section = str((doc.metadata or {}).get("section") or text.splitlines()[0][:50] if text else "Policy")
    root_entity = normalize_entity(re.sub(r"^\d+\.\s*", "", section))

    entities: List[str] = [root_entity]
    relations: List[Tuple[str, str, str]] = []

    for match in _NUMBER_UNIT_RE.finditer(text):
        value_entity = normalize_entity(match.group(0))
        entities.append(value_entity)
        relations.append((root_entity, "has_limit", value_entity))

    for match in _CURRENCY_RE.finditer(text):
        amount_entity = normalize_entity(match.group(1))
        entities.append(amount_entity)
        relations.append((root_entity, "has_amount", amount_entity))

    for role in ("manager", "hr", "it security team", "employees"):
        if role in text.lower():
            entities.append(role)
            relations.append((root_entity, "involves", role))

    return list(dict.fromkeys(entities)), relations


class KnowledgeGraphStore:
    """NetworkX-backed knowledge graph with JSON persistence and multi-hop retrieval."""

    def __init__(self) -> None:
        self.graph: nx.MultiDiGraph = nx.MultiDiGraph()

    def build_from_documents(self, documents: Sequence[Document]) -> Dict[str, int]:
        for doc in documents:
            entities, relations = extract_entities_and_relations(doc)
            source = str((doc.metadata or {}).get("source_file") or "unknown")
            for ent in entities:
                if ent not in self.graph:
                    self.graph.add_node(ent, label=ent, source=source)
            for src, rel, dst in relations:
                self.graph.add_edge(src, dst, relation=rel, evidence=doc.page_content[:240], source_file=source)
        return {"nodes": self.graph.number_of_nodes(), "edges": self.graph.number_of_edges()}

    def retrieve_subgraph(self, query: str, hops: int = 1, max_edges: int = 12) -> Dict[str, Any]:
        q_tokens = set(tokenize(query, remove_stopwords=True))
        seed_nodes = [
            node
            for node in self.graph.nodes
            if q_tokens & set(tokenize(str(node), remove_stopwords=True))
        ]
        visited = set(seed_nodes)
        frontier = set(seed_nodes)
        for _ in range(hops):
            next_frontier = set()
            for node in frontier:
                next_frontier.update(self.graph.successors(node))
                next_frontier.update(self.graph.predecessors(node))
            visited.update(next_frontier)
            frontier = next_frontier

        edges_out: List[Dict[str, Any]] = []
        for u, v, data in self.graph.edges(data=True):
            if u in visited or v in visited:
                edges_out.append({"source": u, "relation": data.get("relation", "related_to"), "target": v})
                if len(edges_out) >= max_edges:
                    break

        context_lines = [f"{e['source']} --[{e['relation']}]--> {e['target']}" for e in edges_out]
        return {
            "seed_nodes": seed_nodes,
            "nodes": sorted(visited),
            "edges": edges_out,
            "context": "\n".join(context_lines),
        }

    def export_visualization_data(self) -> Dict[str, Any]:
        return {
            "nodes": [{"id": n, **d} for n, d in self.graph.nodes(data=True)],
            "edges": [{"source": u, "target": v, **d} for u, v, d in self.graph.edges(data=True)],
        }

    def save_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.export_visualization_data(), indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load_json(cls, path: Path) -> "KnowledgeGraphStore":
        raw = json.loads(path.read_text(encoding="utf-8"))
        store = cls()
        for node in raw.get("nodes", []):
            nid = node["id"]
            attrs = {k: v for k, v in node.items() if k != "id"}
            store.graph.add_node(nid, **attrs)
        for edge in raw.get("edges", []):
            src, dst = edge["source"], edge["target"]
            attrs = {k: v for k, v in edge.items() if k not in ("source", "target")}
            store.graph.add_edge(src, dst, **attrs)
        return store
