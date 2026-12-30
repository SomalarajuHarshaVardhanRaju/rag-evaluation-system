"""
Module 39: Performance & Load Testing Framework.

Provides a local concurrent benchmark runner (P50/P95/P99 latency, throughput RPS,
error rate, normal/stress/spike profiles) safely testable offline without hitting
production endpoints. Companion `tests/locustfile.py` provides Locust scenarios.
"""

from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Literal, Sequence

LoadProfile = Literal["normal", "stress", "spike"]


def _pct(sorted_vals: Sequence[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(float(sorted_vals[0]), 2)
    rank = (p / 100.0) * (len(sorted_vals) - 1)
    lo, hi = math.floor(rank), math.ceil(rank)
    val = sorted_vals[lo] + (rank - lo) * (sorted_vals[hi] - sorted_vals[lo])
    return round(float(val), 2)


def get_profile_config(profile: LoadProfile) -> Dict[str, int]:
    profiles = {
        "normal": {"concurrency": 2, "total_requests": 10},
        "stress": {"concurrency": 8, "total_requests": 40},
        "spike": {"concurrency": 15, "total_requests": 30},
    }
    return profiles[profile]


def run_concurrent_load_test(
    task_fn: Callable[[int], Any],
    *,
    concurrency: int = 4,
    total_requests: int = 20,
    profile: Optional[LoadProfile] = None,
) -> Dict[str, Any]:
    if profile is not None:
        cfg = get_profile_config(profile)
        concurrency = cfg["concurrency"]
        total_requests = cfg["total_requests"]

    concurrency = max(1, min(concurrency, 50))
    total_requests = max(1, min(total_requests, 500))

    latencies: List[float] = []
    errors = 0
    wall_start = time.perf_counter()

    def _run_one(idx: int) -> tuple[bool, float]:
        t0 = time.perf_counter()
        try:
            task_fn(idx)
            return True, (time.perf_counter() - t0) * 1000.0
        except Exception:
            return False, (time.perf_counter() - t0) * 1000.0

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(_run_one, i) for i in range(total_requests)]
        for fut in as_completed(futures):
            ok, ms = fut.result()
            latencies.append(ms)
            if not ok:
                errors += 1

    wall_seconds = max(0.0001, time.perf_counter() - wall_start)
    latencies.sort()

    return {
        "profile": profile or "custom",
        "concurrency": concurrency,
        "total_requests": total_requests,
        "successful_requests": total_requests - errors,
        "failed_requests": errors,
        "error_rate": round(errors / total_requests, 4),
        "throughput_rps": round(total_requests / wall_seconds, 2),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2),
        "p50_latency_ms": _pct(latencies, 50),
        "p95_latency_ms": _pct(latencies, 95),
        "p99_latency_ms": _pct(latencies, 99),
        "duration_seconds": round(wall_seconds, 3),
    }


from typing import Optional
