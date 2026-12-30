"""
Module 30: Vector Database Optimization & ChromaDB Management Utilities.

Provides:
- Collection listing, stats, vector count monitoring
- Embedding dimension validation
- Cosine similarity distribution analysis
- Safe collection metadata export/backup & retrieval latency profiling
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import chromadb

from src.vector_store import CHROMA_PATH


def list_collections(persist_directory: str | Path = CHROMA_PATH) -> List[Dict[str, Any]]:
    client = chromadb.PersistentClient(path=str(persist_directory))
    output: List[Dict[str, Any]] = []
    for col in client.list_collections():
        handle = client.get_collection(col.name)
        output.append({"name": col.name, "count": handle.count(), "metadata": col.metadata or {}})
    return output


def validate_embedding_dimensions(vectors: Sequence[Sequence[float]], expected_dim: Optional[int] = None) -> Dict[str, Any]:
    if not vectors:
        return {"valid": True, "count": 0, "dimension": None, "mismatches": 0}
    target_dim = expected_dim or len(vectors[0])
    mismatches = sum(1 for v in vectors if len(v) != target_dim)
    return {
        "valid": mismatches == 0 and target_dim > 0,
        "count": len(vectors),
        "dimension": target_dim,
        "mismatches": mismatches,
    }


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    if len(vec_a) != len(vec_b) or not vec_a:
        raise ValueError("Vectors must be non-empty and have matching dimensions.")
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return round(dot / (norm_a * norm_b), 6)


def analyze_similarity_distribution(
    query_vector: Sequence[float],
    corpus_vectors: Sequence[Sequence[float]],
) -> Dict[str, Optional[float]]:
    if not corpus_vectors:
        return {"min": None, "max": None, "mean": None}
    scores = [cosine_similarity(query_vector, vec) for vec in corpus_vectors]
    return {
        "min": round(min(scores), 4),
        "max": round(max(scores), 4),
        "mean": round(sum(scores) / len(scores), 4),
    }


def profile_retrieval_latency(
    search_fn: Callable[[str], Any],
    queries: Sequence[str],
) -> Dict[str, Any]:
    latencies: List[float] = []
    for query in queries:
        t0 = time.perf_counter()
        search_fn(query)
        latencies.append((time.perf_counter() - t0) * 1000.0)
    latencies.sort()
    n = len(latencies)
    return {
        "queries": n,
        "avg_ms": round(sum(latencies) / n, 3) if n else None,
        "min_ms": round(latencies[0], 3) if n else None,
        "max_ms": round(latencies[-1], 3) if n else None,
    }


def export_collection_snapshot(
    collection_name: str,
    output_path: Path,
    persist_directory: str | Path = CHROMA_PATH,
) -> Dict[str, Any]:
    client = chromadb.PersistentClient(path=str(persist_directory))
    col = client.get_collection(collection_name)
    data = col.get(include=["documents", "metadatas"])
    payload = {
        "collection_name": collection_name,
        "count": len(data.get("ids") or []),
        "ids": data.get("ids") or [],
        "documents": data.get("documents") or [],
        "metadatas": data.get("metadatas") or [],
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"collection_name": collection_name, "count": payload["count"], "path": str(output_path)}
