"""
Module 26: Advanced RAG Pipeline.

Enhances the existing BM25 + Dense + RRF + Reranking retriever with:
- Query intent detection & adaptive retrieval strategy selection
- Query rewriting & multi-query expansion
- Compound query decomposition
- Parent-child document retrieval & neighboring context expansion
- Metadata-aware filtering
- Context deduplication & structured retrieval diagnostics
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple

from langchain_core.documents import Document

from src.retriever import OkapiBM25Index, get_retriever, local_rerank, reciprocal_rank_fusion, tokenize

logger = logging.getLogger(__name__)

QueryIntent = Literal["factual", "policy_lookup", "comparison", "procedural", "multi_part", "summary"]
RetrievalStrategy = Literal["standard", "multi_query", "decomposed", "metadata_filtered", "parent_child"]

_SYNONYM_MAP: Dict[str, List[str]] = {
    "leave": ["time off", "vacation", "pto"],
    "wfh": ["remote work", "work from home"],
    "remote": ["work from home", "wfh"],
    "salary": ["allowance", "compensation", "reimbursement"],
    "expense": ["reimbursement", "receipt", "claim"],
    "probation": ["trial period", "onboarding review"],
    "security": ["password", "confidential", "api key"],
    "hours": ["schedule", "working hours", "lunch break"],
    "learning": ["training", "certification", "course", "development"],
}

_SPLIT_CONJUNCTIONS = re.compile(r"\s+(?:and also|as well as|and what|and how|;)\s+", re.IGNORECASE)


@dataclass
class RetrievalDiagnostics:
    """Structured telemetry describing how retrieval executed."""

    original_query: str
    rewritten_query: str
    intent: QueryIntent
    strategy: RetrievalStrategy
    sub_queries: List[str] = field(default_factory=list)
    metadata_filter: Optional[Dict[str, Any]] = None
    candidates_before_dedup: int = 0
    unique_returned: int = 0
    latency_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def detect_query_intent(query: str) -> QueryIntent:
    """Classify user query intent heuristically for adaptive retrieval."""
    q = (query or "").strip().lower()
    if any(w in q for w in ("compare", "difference between", "versus", "vs ")):
        return "comparison"
    if any(w in q for w in ("summarize", "summary", "overview", "list all")):
        return "summary"
    if "?" in q and q.count("?") >= 2 or len(_SPLIT_CONJUNCTIONS.split(q)) > 1:
        return "multi_part"
    if any(w in q for w in ("how to", "steps", "process", "procedure", "submit", "request")):
        return "procedural"
    if any(w in q for w in ("policy", "rule", "allowed", "eligible", "requirement")):
        return "policy_lookup"
    return "factual"


def select_retrieval_strategy(
    intent: QueryIntent,
    metadata_filter: Optional[Dict[str, Any]] = None,
    requested: Optional[RetrievalStrategy] = None,
) -> RetrievalStrategy:
    """Choose the best retrieval strategy adaptively based on intent and filters."""
    if requested is not None:
        return requested
    if metadata_filter:
        return "metadata_filtered"
    if intent in ("comparison", "multi_part"):
        return "decomposed"
    if intent in ("procedural", "policy_lookup"):
        return "multi_query"
    if intent == "summary":
        return "parent_child"
    return "standard"


def rewrite_query(query: str) -> str:
    """Normalize shorthand abbreviations and strip filler phrasing."""
    cleaned = re.sub(r"\s+", " ", (query or "").strip())
    replacements = {
        r"\bwfh\b": "remote work",
        r"\bpto\b": "paid annual leave",
        r"\bl&d\b": "learning and development",
        r"\bhrs\b": "working hours",
    }
    for pattern, repl in replacements.items():
        cleaned = re.sub(pattern, repl, cleaned, flags=re.IGNORECASE)
    return cleaned


def decompose_query(query: str, max_parts: int = 4) -> List[str]:
    """Break compound multi-part or comparison questions into focused sub-queries."""
    rewritten = rewrite_query(query)
    if "?" in rewritten and rewritten.count("?") > 1:
        parts = [p.strip() + "?" for p in rewritten.split("?") if p.strip()]
        return parts[:max_parts]

    split_parts = [p.strip() for p in _SPLIT_CONJUNCTIONS.split(rewritten) if len(p.strip()) > 3]
    if len(split_parts) > 1:
        return split_parts[:max_parts]

    return [rewritten]


def generate_multi_queries(query: str, max_variants: int = 3) -> List[str]:
    """Generate lexical query paraphrases using domain synonym expansion."""
    base = rewrite_query(query)
    variants: List[str] = [base]
    lowered = base.lower()

    for term, synonyms in _SYNONYM_MAP.items():
        if term in lowered:
            for syn in synonyms:
                alt = re.sub(rf"\b{re.escape(term)}\b", syn, base, flags=re.IGNORECASE)
                if alt.lower() not in {v.lower() for v in variants}:
                    variants.append(alt)
                    if len(variants) >= max_variants:
                        return variants
    return variants


def deduplicate_documents(documents: Sequence[Document]) -> List[Document]:
    """Remove duplicate chunks while preserving ranking order."""
    seen: set[str] = set()
    unique: List[Document] = []
    for doc in documents:
        meta = doc.metadata or {}
        chunk_id = meta.get("chunk_id")
        key = str(chunk_id) if chunk_id else re.sub(r"\s+", " ", (doc.page_content or "").strip().lower())
        if key in seen:
            continue
        seen.add(key)
        unique.append(doc)
    return unique


def filter_documents_by_metadata(
    documents: Sequence[Document],
    metadata_filter: Optional[Dict[str, Any]],
) -> List[Document]:
    """Filter documents matching all specified metadata key/value constraints."""
    if not metadata_filter:
        return list(documents)
    matched: List[Document] = []
    for doc in documents:
        meta = doc.metadata or {}
        ok = True
        for key, expected in metadata_filter.items():
            actual = meta.get(key)
            if isinstance(expected, str) and isinstance(actual, str):
                if expected.lower() not in actual.lower():
                    ok = False
                    break
            elif actual != expected:
                ok = False
                break
        if ok:
            matched.append(doc)
    return matched


def build_parent_child_chunks(
    parent_documents: Sequence[Document],
    child_chunk_size: int = 250,
    child_overlap: int = 50,
) -> Tuple[List[Document], Dict[str, Document]]:
    """
    Split parent section documents into smaller child retrieval chunks mapped back
    to their full parent document by `parent_id`.
    """
    parent_store: Dict[str, Document] = {}
    children: List[Document] = []

    for p_idx, parent in enumerate(parent_documents):
        parent_id = str((parent.metadata or {}).get("chunk_id") or f"parent-{p_idx}")
        parent_store[parent_id] = parent
        text = (parent.page_content or "").strip()
        if len(text) <= child_chunk_size:
            child_meta = {**(parent.metadata or {}), "parent_id": parent_id, "is_child": True}
            children.append(Document(page_content=text, metadata=child_meta))
            continue

        step = max(1, child_chunk_size - child_overlap)
        for c_idx, start in enumerate(range(0, len(text), step)):
            piece = text[start : start + child_chunk_size].strip()
            if not piece:
                continue
            child_meta = {
                **(parent.metadata or {}),
                "parent_id": parent_id,
                "child_index": c_idx,
                "is_child": True,
            }
            children.append(Document(page_content=piece, metadata=child_meta))
            if start + child_chunk_size >= len(text):
                break

    return children, parent_store


def expand_to_parents(
    child_docs: Sequence[Document],
    parent_store: Dict[str, Document],
) -> List[Document]:
    """Promote retrieved child chunks to their full deduplicated parent documents."""
    promoted: List[Document] = []
    seen_parents: set[str] = set()
    for doc in child_docs:
        parent_id = (doc.metadata or {}).get("parent_id")
        if parent_id and parent_id in parent_store:
            if parent_id not in seen_parents:
                seen_parents.add(parent_id)
                promoted.append(parent_store[parent_id])
        else:
            promoted.append(doc)
    return deduplicate_documents(promoted)


def expand_neighboring_context(
    retrieved: Sequence[Document],
    all_chunks: Sequence[Document],
    window: int = 1,
) -> List[Document]:
    """Expand retrieved chunks with neighboring chunks sharing the same source & page."""
    if window <= 0 or not all_chunks:
        return list(retrieved)

    indexed: Dict[Tuple[str, int, int], Document] = {}
    for doc in all_chunks:
        meta = doc.metadata or {}
        src = str(meta.get("source_file") or meta.get("source") or "")
        page = int(meta.get("page", 0)) if meta.get("page") is not None else 0
        cidx = int(meta.get("chunk_index", -1)) if meta.get("chunk_index") is not None else -1
        if cidx >= 0:
            indexed[(src, page, cidx)] = doc

    expanded: List[Document] = []
    for doc in retrieved:
        expanded.append(doc)
        meta = doc.metadata or {}
        src = str(meta.get("source_file") or meta.get("source") or "")
        page = int(meta.get("page", 0)) if meta.get("page") is not None else 0
        cidx = int(meta.get("chunk_index", -1)) if meta.get("chunk_index") is not None else -1
        if cidx >= 0:
            for offset in range(-window, window + 1):
                if offset == 0:
                    continue
                neighbor = indexed.get((src, page, cidx + offset))
                if neighbor is not None:
                    expanded.append(neighbor)

    return deduplicate_documents(expanded)


class AdvancedRAGPipeline:
    """
    Adaptive retrieval orchestrator wrapping the existing hybrid retriever
    or an injected retriever/corpus (fully testable offline).
    """

    def __init__(
        self,
        corpus: Optional[Sequence[Document]] = None,
        retriever_fn: Optional[Callable[[str, int], List[Document]]] = None,
        default_k: int = 3,
    ) -> None:
        self.corpus: List[Document] = list(corpus) if corpus is not None else []
        self._retriever_fn = retriever_fn
        self.default_k = default_k
        self._bm25: Optional[OkapiBM25Index] = (
            OkapiBM25Index(self.corpus) if self.corpus else None
        )
        self._children, self._parent_store = (
            build_parent_child_chunks(self.corpus) if self.corpus else ([], {})
        )
        self._child_bm25: Optional[OkapiBM25Index] = (
            OkapiBM25Index(self._children) if self._children else None
        )

    def _retrieve_base(self, query: str, k: int) -> List[Document]:
        if self._retriever_fn is not None:
            return self._retriever_fn(query, k)
        if self._bm25 is not None:
            scored = self._bm25.search(query, k=k)
            fused = reciprocal_rank_fusion(dense_results=[], bm25_results=scored, rrf_k=60)
            return local_rerank(query, fused, top_k=k)
        retriever = get_retriever(k=k)
        return retriever.invoke(query)

    def retrieve(
        self,
        query: str,
        *,
        k: Optional[int] = None,
        strategy: Optional[RetrievalStrategy] = None,
        metadata_filter: Optional[Dict[str, Any]] = None,
        expand_neighbors: int = 0,
    ) -> Tuple[List[Document], RetrievalDiagnostics]:
        top_k = k or self.default_k
        started = time.perf_counter()

        rewritten = rewrite_query(query)
        intent = detect_query_intent(rewritten)
        chosen = select_retrieval_strategy(intent, metadata_filter=metadata_filter, requested=strategy)

        sub_queries: List[str] = [rewritten]
        collected: List[Document] = []

        if chosen == "decomposed":
            sub_queries = decompose_query(rewritten)
            for sq in sub_queries:
                collected.extend(self._retrieve_base(sq, max(2, top_k)))
        elif chosen == "multi_query":
            sub_queries = generate_multi_queries(rewritten)
            for sq in sub_queries:
                collected.extend(self._retrieve_base(sq, max(2, top_k)))
        elif chosen == "parent_child" and self._child_bm25 is not None:
            child_hits = [doc for doc, _ in self._child_bm25.search(rewritten, k=top_k * 2)]
            collected = expand_to_parents(child_hits, self._parent_store)
        else:
            collected = self._retrieve_base(rewritten, top_k * (2 if metadata_filter else 1))

        before_dedup = len(collected)
        if metadata_filter:
            collected = filter_documents_by_metadata(collected, metadata_filter)

        unique_docs = deduplicate_documents(collected)[:top_k]
        if expand_neighbors > 0 and self.corpus:
            unique_docs = expand_neighboring_context(unique_docs, self.corpus, window=expand_neighbors)

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        diag = RetrievalDiagnostics(
            original_query=query,
            rewritten_query=rewritten,
            intent=intent,
            strategy=chosen,
            sub_queries=sub_queries,
            metadata_filter=metadata_filter,
            candidates_before_dedup=before_dedup,
            unique_returned=len(unique_docs),
            latency_ms=elapsed_ms,
        )
        return unique_docs, diag
