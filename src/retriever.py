"""
Module 16 (Phases 3 & 4): Hybrid Retrieval (Dense + BM25), RRF Fusion & Local Reranking.

Pipeline:
1. Dense vector search via ChromaDB (Gemini embeddings).
2. Okapi BM25 keyword retrieval over deduplicated collection chunks (zero extra deps).
3. Reciprocal Rank Fusion (RRF) to merge dense and sparse rankings robustly.
4. Fast local reranker combining RRF score, query-term coverage, bigram phrase
   matching, section-heading alignment, and chunk-type prioritization
   (preferring policy chunks over question-only lists).
5. Returns top-k unique LangChain Document objects in descending relevance order.
"""

from __future__ import annotations

import logging
import math
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

if __package__:
    from .vector_store import COLLECTION_NAME, load_vector_store
else:
    from vector_store import COLLECTION_NAME, load_vector_store

logger = logging.getLogger(__name__)

# Lightweight English stopword set (preserves domain words & numbers)
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
        "for", "from", "how", "in", "is", "it", "many", "may", "must", "of",
        "on", "or", "per", "should", "the", "their", "this", "to", "what",
        "when", "where", "which", "who", "with", "within", "would", "you",
        "your", "about", "there", "have", "has", "been", "being", "will",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9]+(?::[0-9]+)?")


def tokenize(text: str, remove_stopwords: bool = True) -> List[str]:
    """
    Tokenize text for BM25 and lexical reranking.

    Removes commas inside numbers (e.g., '15,000' -> '15000') so numeric policy
    thresholds match regardless of formatting.
    """
    if not text:
        return []
    normalized = re.sub(r"(?<=\d),(?=\d)", "", text.lower())
    tokens = _TOKEN_RE.findall(normalized)
    if remove_stopwords:
        filtered = [t for t in tokens if t not in _STOPWORDS]
        return filtered if filtered else tokens
    return tokens


def _doc_key(doc: Document) -> str:
    """Stable deduplication key for a retrieved Document."""
    meta = doc.metadata or {}
    chunk_id = meta.get("chunk_id")
    if chunk_id:
        return str(chunk_id)
    source = os.path.basename(str(meta.get("source", "unknown"))).lower()
    page = meta.get("page", 0)
    content = re.sub(r"\s+", " ", (doc.page_content or "").strip())
    return f"{source}|{page}|{content}"


class OkapiBM25Index:
    """Zero-dependency Okapi BM25 index over LangChain Documents."""

    def __init__(
        self,
        documents: Sequence[Document],
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self.documents: List[Document] = list(documents)
        self.k1 = k1
        self.b = b

        self.doc_tokens: List[List[str]] = [
            tokenize(
                f"{(doc.metadata or {}).get('section', '')} {doc.page_content}"
            )
            for doc in self.documents
        ]
        self.doc_freqs: Counter[str] = Counter()
        self.term_counts: List[Counter[str]] = []
        self.doc_lengths: List[int] = []

        for tokens in self.doc_tokens:
            counts = Counter(tokens)
            self.term_counts.append(counts)
            self.doc_lengths.append(len(tokens))
            for term in counts.keys():
                self.doc_freqs[term] += 1

        total_docs = len(self.documents)
        self.avg_doc_len = (
            sum(self.doc_lengths) / total_docs if total_docs > 0 else 1.0
        )
        self.idf: Dict[str, float] = {
            term: math.log(1.0 + (total_docs - df + 0.5) / (df + 0.5))
            for term, df in self.doc_freqs.items()
        }

    def search(self, query: str, k: int = 8) -> List[Tuple[Document, float]]:
        """Score and return top-k documents ordered by descending BM25 score."""
        if not self.documents:
            return []

        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        scored: List[Tuple[Document, float]] = []
        for idx, doc in enumerate(self.documents):
            counts = self.term_counts[idx]
            doc_len = self.doc_lengths[idx]
            score = 0.0
            for term in query_tokens:
                tf = counts.get(term, 0)
                if tf == 0:
                    continue
                idf = self.idf.get(term, 0.0)
                denom = tf + self.k1 * (
                    1.0 - self.b + self.b * (doc_len / (self.avg_doc_len or 1.0))
                )
                score += idf * ((tf * (self.k1 + 1.0)) / denom)
            scored.append((doc, score))

        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:k]


def reciprocal_rank_fusion(
    dense_results: Sequence[Tuple[Document, float]],
    bm25_results: Sequence[Tuple[Document, float]],
    rrf_k: int = 60,
    dense_weight: float = 1.0,
    bm25_weight: float = 1.0,
) -> List[Dict[str, Any]]:
    """
    Merge dense vector and BM25 rankings using Reciprocal Rank Fusion (RRF).

    score(d) = w_dense / (rrf_k + rank_dense) + w_bm25 / (rrf_k + rank_bm25)
    """
    fused: Dict[str, Dict[str, Any]] = {}

    for rank, (doc, dense_score) in enumerate(dense_results, start=1):
        key = _doc_key(doc)
        entry = fused.setdefault(
            key,
            {
                "document": doc,
                "dense_rank": None,
                "bm25_rank": None,
                "dense_score": 0.0,
                "bm25_score": 0.0,
                "rrf_score": 0.0,
            },
        )
        entry["dense_rank"] = rank
        entry["dense_score"] = float(dense_score)
        entry["rrf_score"] += dense_weight / (rrf_k + rank)

    for rank, (doc, bm25_score) in enumerate(bm25_results, start=1):
        key = _doc_key(doc)
        entry = fused.setdefault(
            key,
            {
                "document": doc,
                "dense_rank": None,
                "bm25_rank": None,
                "dense_score": 0.0,
                "bm25_score": 0.0,
                "rrf_score": 0.0,
            },
        )
        entry["bm25_rank"] = rank
        entry["bm25_score"] = float(bm25_score)
        entry["rrf_score"] += bm25_weight / (rrf_k + rank)

    ranked = sorted(fused.values(), key=lambda x: x["rrf_score"], reverse=True)
    return ranked


def local_rerank(
    query: str,
    candidates: Sequence[Dict[str, Any]],
    top_k: int = 3,
    question_chunk_penalty: float = 0.35,
) -> List[Document]:
    """
    Local, free, zero-latency reranker over RRF-fused candidate documents.

    Combines:
    - Normalized RRF fusion score (0.40)
    - Query term coverage in section + content (0.25)
    - Section-heading alignment with query terms (0.20)
    - Adjacent query bigram phrase match bonus (0.15)
    - Down-weighting of question-list chunks (e.g., Practice Questions) so
      authoritative policy text ranks ahead of unanswered question lists.
    """
    if not candidates:
        return []

    query_tokens = tokenize(query, remove_stopwords=True)
    query_token_set = set(query_tokens)
    query_bigrams = [
        (query_tokens[i], query_tokens[i + 1])
        for i in range(len(query_tokens) - 1)
    ]

    max_rrf = max((c["rrf_score"] for c in candidates), default=1.0) or 1.0
    reranked_entries: List[Tuple[float, Dict[str, Any]]] = []

    for entry in candidates:
        doc: Document = entry["document"]
        meta = dict(doc.metadata or {})
        section = str(meta.get("section", ""))
        chunk_type = str(meta.get("chunk_type", "policy")).lower()

        section_tokens = set(tokenize(section, remove_stopwords=True))
        full_tokens = tokenize(f"{section} {doc.page_content}", remove_stopwords=True)
        full_token_set = set(full_tokens)

        rrf_norm = entry["rrf_score"] / max_rrf

        if query_token_set:
            term_coverage = len(query_token_set & full_token_set) / len(query_token_set)
            section_alignment = len(query_token_set & section_tokens) / len(query_token_set)
        else:
            term_coverage = 0.0
            section_alignment = 0.0

        if query_bigrams:
            doc_bigrams = {
                (full_tokens[i], full_tokens[i + 1])
                for i in range(len(full_tokens) - 1)
            }
            bigram_score = sum(1 for bg in query_bigrams if bg in doc_bigrams) / len(
                query_bigrams
            )
        else:
            bigram_score = 0.0

        raw_score = (
            0.40 * rrf_norm
            + 0.25 * term_coverage
            + 0.20 * section_alignment
            + 0.15 * bigram_score
        )

        # Prefer policy/answer sections over standalone question lists
        if chunk_type == "questions" or "practice question" in doc.page_content[:60].lower():
            final_score = raw_score * question_chunk_penalty
        else:
            final_score = raw_score

        reranked_entries.append((final_score, entry))

    reranked_entries.sort(key=lambda pair: pair[0], reverse=True)

    output_docs: List[Document] = []
    seen_keys = set()

    for rerank_score, entry in reranked_entries:
        doc: Document = entry["document"]
        key = _doc_key(doc)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        new_meta = dict(doc.metadata or {})
        new_meta["dense_score"] = round(entry["dense_score"], 4)
        new_meta["bm25_score"] = round(entry["bm25_score"], 4)
        new_meta["rrf_score"] = round(entry["rrf_score"], 6)
        new_meta["rerank_score"] = round(rerank_score, 4)
        if entry["dense_rank"] is not None:
            new_meta["dense_rank"] = entry["dense_rank"]
        if entry["bm25_rank"] is not None:
            new_meta["bm25_rank"] = entry["bm25_rank"]

        output_docs.append(Document(page_content=doc.page_content, metadata=new_meta))
        if len(output_docs) >= top_k:
            break

    return output_docs


def _load_unique_corpus(vector_store: Any) -> List[Document]:
    """Load all unique documents from a Chroma vector store for BM25 indexing."""
    raw = vector_store.get(include=["documents", "metadatas"])
    docs = raw.get("documents") or []
    metadatas = raw.get("metadatas") or []

    unique_docs: List[Document] = []
    seen_keys = set()

    for text, meta in zip(docs, metadatas):
        doc = Document(page_content=text, metadata=dict(meta or {}))
        key = _doc_key(doc)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        unique_docs.append(doc)

    return unique_docs


class HybridRerankRetriever(BaseRetriever):
    """
    LangChain-compatible retriever combining ChromaDB dense search, Okapi BM25
    keyword search, Reciprocal Rank Fusion (RRF), and local reranking.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    vector_store: Any
    k: int = 3
    candidate_k: int = 10
    rrf_k: int = 60
    dense_weight: float = 1.0
    bm25_weight: float = 1.0
    use_reranker: bool = True
    _bm25_index: Optional[OkapiBM25Index] = None
    _corpus_size: int = -1

    def _get_bm25_index(self) -> OkapiBM25Index:
        corpus = _load_unique_corpus(self.vector_store)
        if self._bm25_index is None or len(corpus) != self._corpus_size:
            self._bm25_index = OkapiBM25Index(corpus)
            self._corpus_size = len(corpus)
            logger.debug("Built BM25 index over %d unique chunk(s).", self._corpus_size)
        return self._bm25_index

    def retrieve_with_timings(
        self,
        query: str,
    ) -> Tuple[List[Document], Dict[str, float]]:
        """
        Execute hybrid retrieval and local reranking with separate stage timings.

        Returns:
            Tuple of (documents, {"retrieval_latency_ms": ..., "reranking_latency_ms": ...}).
        """
        if not query or not query.strip():
            raise ValueError("Query cannot be empty.")

        retrieval_start = time.perf_counter()
        bm25_index = self._get_bm25_index()
        if not bm25_index.documents:
            logger.warning("Vector store collection is empty; returning no documents.")
            return [], {"retrieval_latency_ms": 0.0, "reranking_latency_ms": 0.0}

        pool_size = min(max(self.candidate_k, self.k * 3), len(bm25_index.documents))

        # 1. Dense vector search (convert L2 distance to bounded [0, 1] similarity)
        raw_dense = self.vector_store.similarity_search_with_score(query, k=pool_size)
        dense_results: List[Tuple[Document, float]] = [
            (doc, 1.0 / (1.0 + max(float(distance), 0.0)))
            for doc, distance in raw_dense
        ]

        # 2. BM25 keyword search
        bm25_results = bm25_index.search(query, k=pool_size)

        # 3. Reciprocal Rank Fusion
        fused = reciprocal_rank_fusion(
            dense_results=dense_results,
            bm25_results=bm25_results,
            rrf_k=self.rrf_k,
            dense_weight=self.dense_weight,
            bm25_weight=self.bm25_weight,
        )
        retrieval_latency_ms = round((time.perf_counter() - retrieval_start) * 1000.0, 2)

        # 4. Local reranking (or pure RRF ordering if disabled)
        rerank_start = time.perf_counter()
        if self.use_reranker:
            final_docs = local_rerank(query=query, candidates=fused, top_k=self.k)
            reranking_latency_ms = round((time.perf_counter() - rerank_start) * 1000.0, 2)
        else:
            final_docs = []
            for entry in fused[: self.k]:
                doc = entry["document"]
                meta = dict(doc.metadata or {})
                meta["dense_score"] = round(entry["dense_score"], 4)
                meta["bm25_score"] = round(entry["bm25_score"], 4)
                meta["rrf_score"] = round(entry["rrf_score"], 6)
                final_docs.append(Document(page_content=doc.page_content, metadata=meta))
            reranking_latency_ms = 0.0

        logger.info(
            "Hybrid retrieval for '%s' returned %d doc(s) (pool=%d, top_section='%s').",
            query[:60],
            len(final_docs),
            pool_size,
            final_docs[0].metadata.get("section", "N/A") if final_docs else "NONE",
        )
        return final_docs, {
            "retrieval_latency_ms": retrieval_latency_ms,
            "reranking_latency_ms": reranking_latency_ms,
        }

    def _get_relevant_documents(
        self,
        query: str,
        *,
        run_manager: Optional[CallbackManagerForRetrieverRun] = None,
    ) -> List[Document]:
        docs, _ = self.retrieve_with_timings(query)
        return docs


def get_retriever(
    k: int = 3,
    collection_name: str = COLLECTION_NAME,
    use_hybrid: bool = True,
    use_reranker: bool = True,
    candidate_k: int = 10,
    rrf_k: int = 60,
) -> BaseRetriever:
    """
    Create a retriever backed by the existing ChromaDB vector store.

    Defaults to Hybrid Search (Dense + BM25 + RRF) with local reranking.
    Set `use_hybrid=False` to fall back to dense-only similarity search.
    """
    vector_store = load_vector_store(collection_name=collection_name)

    if not use_hybrid:
        return vector_store.as_retriever(
            search_type="similarity",
            search_kwargs={"k": k},
        )

    return HybridRerankRetriever(
        vector_store=vector_store,
        k=k,
        candidate_k=candidate_k,
        rrf_k=rrf_k,
        use_reranker=use_reranker,
    )


def retrieve_documents(
    query: str,
    k: int = 3,
    use_hybrid: bool = True,
    use_reranker: bool = True,
) -> List[Document]:
    """Retrieve the top-k most relevant unique chunks for a query."""
    if not query or not query.strip():
        raise ValueError("Query cannot be empty.")

    retriever = get_retriever(
        k=k,
        use_hybrid=use_hybrid,
        use_reranker=use_reranker,
    )
    return retriever.invoke(query)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )

    test_queries = [
        "How many annual paid leave days are employees entitled to?",
        "How many sick leave days are available?",
        "What is the remote work policy?",
        "What is the probation period?",
        "What is the expense submission deadline?",
        "What is the annual learning allowance?",
    ]

    retriever = get_retriever(k=3)
    for query in test_queries:
        print("\n" + "=" * 75)
        print(f"Query: {query}")
        results = retriever.invoke(query)
        for index, doc in enumerate(results, start=1):
            meta = doc.metadata or {}
            print(
                f"  [{index}] Section: {meta.get('section', 'N/A')} | "
                f"Page: {meta.get('page_number', int(meta.get('page', 0)) + 1)} | "
                f"Rerank: {meta.get('rerank_score', 'N/A')} | "
                f"RRF: {meta.get('rrf_score', 'N/A')} | "
                f"Dense: {meta.get('dense_score', 'N/A')} | "
                f"BM25: {meta.get('bm25_score', 'N/A')}"
            )
            snippet = doc.page_content.replace("\n", " ")[:140]
            print(f"      Snippet: {snippet}...")
