"""
Module 28: Hybrid Search Parameter Optimization & Benchmarking.

Tunes BM25 (`k1`, `b`), RRF (`rrf_k`, `dense_weight`, `bm25_weight`), and `top_k`
using real retrieval metrics (Hit@K, MRR, NDCG@K) and latency profiling.
"""

from __future__ import annotations

import itertools
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from langchain_core.documents import Document

from src.advanced_evaluation import compute_hit_at_k, compute_mrr, compute_ndcg_at_k
from src.retriever import OkapiBM25Index, reciprocal_rank_fusion


@dataclass(frozen=True)
class HybridSearchConfig:
    bm25_k1: float = 1.5
    bm25_b: float = 0.75
    rrf_k: int = 60
    dense_weight: float = 1.0
    bm25_weight: float = 1.0
    top_k: int = 3


def _doc_id(doc: Document) -> str:
    return str((doc.metadata or {}).get("chunk_id") or (doc.metadata or {}).get("id") or doc.page_content[:40])


def benchmark_hybrid_config(
    corpus: Sequence[Document],
    queries: Sequence[Dict[str, Any]],
    config: HybridSearchConfig,
    dense_search_fn: Optional[Callable[[str, int], List[Tuple[Document, float]]]] = None,
) -> Dict[str, Any]:
    """
    Evaluate one HybridSearchConfig against labeled queries:
      [{"query": "...", "relevant_ids": ["..."]}, ...]
    """
    bm25 = OkapiBM25Index(corpus, k1=config.bm25_k1, b=config.bm25_b)
    hits: List[float] = []
    mrrs: List[float] = []
    ndcgs: List[float] = []
    latencies: List[float] = []

    for item in queries:
        query = item["query"]
        relevant = item.get("relevant_ids", [])
        started = time.perf_counter()

        bm25_res = bm25.search(query, k=max(config.top_k * 3, 6))
        dense_res = dense_search_fn(query, max(config.top_k * 3, 6)) if dense_search_fn else []
        fused = reciprocal_rank_fusion(
            dense_results=dense_res,
            bm25_results=bm25_res,
            rrf_k=config.rrf_k,
            dense_weight=config.dense_weight,
            bm25_weight=config.bm25_weight,
        )
        retrieved_ids = [_doc_id(entry["document"]) for entry in fused[: config.top_k]]
        latencies.append((time.perf_counter() - started) * 1000.0)

        hits.append(compute_hit_at_k(retrieved_ids, relevant, config.top_k))
        mrrs.append(compute_mrr(retrieved_ids, relevant))
        ndcgs.append(compute_ndcg_at_k(retrieved_ids, relevant, config.top_k))

    n = max(1, len(queries))
    return {
        "config": asdict(config),
        "hit_at_k": round(sum(hits) / n, 4),
        "mrr": round(sum(mrrs) / n, 4),
        "ndcg_at_k": round(sum(ndcgs) / n, 4),
        "avg_latency_ms": round(sum(latencies) / n, 3),
        "combined_score": round((sum(mrrs) / n) * 0.5 + (sum(ndcgs) / n) * 0.3 + (sum(hits) / n) * 0.2, 4),
    }


def grid_search_hybrid_configs(
    corpus: Sequence[Document],
    queries: Sequence[Dict[str, Any]],
    *,
    k1_values: Sequence[float] = (1.2, 1.5, 1.8),
    b_values: Sequence[float] = (0.5, 0.75),
    rrf_k_values: Sequence[int] = (30, 60),
    weight_pairs: Sequence[Tuple[float, float]] = ((1.0, 1.0), (1.5, 1.0), (1.0, 1.5)),
    top_k_values: Sequence[int] = (3,),
    dense_search_fn: Optional[Callable[[str, int], List[Tuple[Document, float]]]] = None,
) -> Dict[str, Any]:
    """Run grid search over hybrid retrieval parameters and return ranked configs."""
    results: List[Dict[str, Any]] = []
    for k1, b, rrf_k, (dw, bw), top_k in itertools.product(
        k1_values, b_values, rrf_k_values, weight_pairs, top_k_values
    ):
        cfg = HybridSearchConfig(
            bm25_k1=k1,
            bm25_b=b,
            rrf_k=rrf_k,
            dense_weight=dw,
            bm25_weight=bw,
            top_k=top_k,
        )
        results.append(benchmark_hybrid_config(corpus, queries, cfg, dense_search_fn=dense_search_fn))

    results.sort(key=lambda r: (r["combined_score"], -r["avg_latency_ms"]), reverse=True)
    return {
        "total_configs_tested": len(results),
        "best": results[0] if results else None,
        "ranked_results": results,
    }
