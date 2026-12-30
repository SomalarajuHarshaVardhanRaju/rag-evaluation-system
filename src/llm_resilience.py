"""
Module 21: Gemini Reliability — Retry with Exponential Backoff, Timeout & Circuit Breaker.

Features:
- Configurable retries with exponential backoff and bounded jitter for transient errors.
- Fails fast on permanent errors (e.g., invalid API key, 400/401/403/404, ValueError).
- Thread-safe Circuit Breaker supporting CLOSED, OPEN, and HALF_OPEN states.
- Safe `CircuitBreakerOpenError` so FastAPI can return HTTP 503 without leaking secrets.
"""

from __future__ import annotations

import logging
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


class CircuitState(str, Enum):
    """Supported circuit breaker states."""

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitBreakerOpenError(RuntimeError):
    """Raised when a call is rejected because the circuit breaker is OPEN."""

    def __init__(self, retry_after_seconds: float, message: Optional[str] = None) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds) + 1)
        super().__init__(
            message
            or f"Gemini service temporarily unavailable (circuit open). Retry after {self.retry_after_seconds}s."
        )


@dataclass(frozen=True)
class ResilienceConfig:
    """Configurable retry, timeout, and circuit breaker parameters."""

    timeout_seconds: float = 30.0
    max_retries: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 10.0
    failure_threshold: int = 5
    recovery_seconds: float = 30.0
    half_open_successes: int = 1


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return max(minimum, val)


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(minimum, val)


def get_resilience_config() -> ResilienceConfig:
    """Load resilience settings from environment variables."""
    return ResilienceConfig(
        timeout_seconds=_env_float("GEMINI_TIMEOUT_SECONDS", 30.0, minimum=1.0),
        max_retries=_env_int("GEMINI_MAX_RETRIES", 3, minimum=0),
        base_delay_seconds=_env_float("GEMINI_RETRY_BASE_DELAY_SECONDS", 1.0, minimum=0.0),
        max_delay_seconds=_env_float("GEMINI_RETRY_MAX_DELAY_SECONDS", 10.0, minimum=0.0),
        failure_threshold=_env_int("GEMINI_CIRCUIT_FAILURE_THRESHOLD", 5, minimum=1),
        recovery_seconds=_env_float("GEMINI_CIRCUIT_RECOVERY_SECONDS", 30.0, minimum=0.1),
        half_open_successes=_env_int("GEMINI_CIRCUIT_HALF_OPEN_SUCCESSES", 1, minimum=1),
    )


# Permanent error indicators that must NEVER be retried
_PERMANENT_ERROR_MARKERS = (
    "api_key_invalid",
    "api key not valid",
    "invalid api key",
    "invalid_argument",
    "unauthenticated",
    "permission_denied",
    "permission denied",
    "unauthorized",
    "forbidden",
    "not_found",
    "status code: 400",
    "status code: 401",
    "status code: 403",
    "status code: 404",
    "error code: 400",
    "error code: 401",
    "error code: 403",
    "error code: 404",
)

# Transient error indicators safe to retry with exponential backoff
_TRANSIENT_ERROR_MARKERS = (
    "429",
    "500",
    "502",
    "503",
    "504",
    "rate limit",
    "resource_exhausted",
    "quota",
    "unavailable",
    "deadline_exceeded",
    "timeout",
    "timed out",
    "connection error",
    "connection reset",
    "server disconnected",
    "temporarily unavailable",
    "overloaded",
)


def is_transient_gemini_error(error: Exception) -> bool:
    """
    Classify whether an exception from Gemini is transient (retryable).

    Permanent client/auth errors (invalid API key, 400/401/403/404, ValueError)
    strictly return False so retries never mask configuration failures.
    """
    if isinstance(error, (ValueError, KeyError, TypeError)):
        return False

    if isinstance(error, (TimeoutError, FutureTimeoutError, ConnectionError)):
        return True

    # Inspect structured HTTP status codes when present on SDK exceptions
    status_code = getattr(error, "status_code", None) or getattr(error, "code", None)
    if isinstance(status_code, int):
        if status_code in (400, 401, 403, 404):
            return False
        if status_code in (429, 500, 502, 503, 504):
            return True

    message = str(error).lower()
    if any(marker in message for marker in _PERMANENT_ERROR_MARKERS):
        return False
    return any(marker in message for marker in _TRANSIENT_ERROR_MARKERS)


class CircuitBreaker:
    """Thread-safe circuit breaker supporting CLOSED, OPEN, and HALF_OPEN states."""

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_seconds: float = 30.0,
        half_open_successes: int = 1,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.recovery_seconds = max(0.0, float(recovery_seconds))
        self.half_open_successes = max(1, int(half_open_successes))
        self._clock = clock

        self._lock = threading.Lock()
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._half_open_success_count = 0
        self._opened_at: Optional[float] = None

    @property
    def state(self) -> CircuitState:
        with self._lock:
            self._maybe_transition_to_half_open()
            return self._state

    def configure(
        self,
        *,
        failure_threshold: int,
        recovery_seconds: float,
        half_open_successes: int = 1,
    ) -> None:
        with self._lock:
            self.failure_threshold = max(1, int(failure_threshold))
            self.recovery_seconds = max(0.0, float(recovery_seconds))
            self.half_open_successes = max(1, int(half_open_successes))

    def reset(self) -> None:
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            self._half_open_success_count = 0
            self._opened_at = None

    def _maybe_transition_to_half_open(self) -> None:
        if self._state == CircuitState.OPEN and self._opened_at is not None:
            elapsed = self._clock() - self._opened_at
            if elapsed >= self.recovery_seconds:
                self._state = CircuitState.HALF_OPEN
                self._half_open_success_count = 0
                logger.info("Gemini circuit breaker transitioned OPEN -> HALF_OPEN")

    def allow_request(self) -> None:
        """Raise CircuitBreakerOpenError if the circuit is currently OPEN."""
        with self._lock:
            self._maybe_transition_to_half_open()
            if self._state == CircuitState.OPEN:
                elapsed = self._clock() - (self._opened_at or self._clock())
                remaining = max(0.0, self.recovery_seconds - elapsed)
                raise CircuitBreakerOpenError(retry_after_seconds=remaining)

    def record_success(self) -> None:
        with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._half_open_success_count += 1
                if self._half_open_success_count >= self.half_open_successes:
                    self._state = CircuitState.CLOSED
                    self._failure_count = 0
                    self._half_open_success_count = 0
                    self._opened_at = None
                    logger.info("Gemini circuit breaker transitioned HALF_OPEN -> CLOSED")
            else:
                self._failure_count = 0

    def record_failure(self) -> None:
        with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
                self._half_open_success_count = 0
                logger.warning("Gemini circuit breaker transitioned HALF_OPEN -> OPEN")
                return

            self._failure_count += 1
            if (
                self._state == CircuitState.CLOSED
                and self._failure_count >= self.failure_threshold
            ):
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
                logger.warning(
                    "Gemini circuit breaker transitioned CLOSED -> OPEN after %d consecutive failures",
                    self._failure_count,
                )


gemini_circuit_breaker = CircuitBreaker()


def _call_with_timeout(fn: Callable[[], T], timeout_seconds: float) -> T:
    """Run a synchronous callable bounded by `timeout_seconds`."""
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(fn)
    try:
        return future.result(timeout=timeout_seconds)
    except FutureTimeoutError as exc:
        future.cancel()
        raise TimeoutError(f"Gemini call timed out after {timeout_seconds:.1f}s.") from exc
    finally:
        # Non-blocking shutdown prevents hanging if an SDK call ignores cancellation
        executor.shutdown(wait=False, cancel_futures=True)


def invoke_llm_with_resilience(
    fn: Callable[[], T],
    *,
    operation: str = "llm_generation",
    circuit_breaker: Optional[CircuitBreaker] = None,
    config: Optional[ResilienceConfig] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> T:
    """
    Invoke a Gemini LLM callable guarded by circuit breaker, timeout, and
    exponential-backoff retries for transient errors only.
    """
    cfg = config or get_resilience_config()
    breaker = circuit_breaker or gemini_circuit_breaker
    if circuit_breaker is None:
        breaker.configure(
            failure_threshold=cfg.failure_threshold,
            recovery_seconds=cfg.recovery_seconds,
            half_open_successes=cfg.half_open_successes,
        )

    breaker.allow_request()

    last_error: Optional[Exception] = None
    total_attempts = 1 + max(0, cfg.max_retries)

    for attempt in range(1, total_attempts + 1):
        try:
            result = _call_with_timeout(fn, cfg.timeout_seconds)
            breaker.record_success()
            return result
        except Exception as error:
            last_error = error
            transient = is_transient_gemini_error(error)

            if not transient:
                logger.warning(
                    "Non-retryable error during %s (%s); failing fast without retry.",
                    operation,
                    type(error).__name__,
                )
                raise

            breaker.record_failure()

            if attempt >= total_attempts:
                logger.error(
                    "Exhausted %d attempt(s) for %s (%s).",
                    total_attempts,
                    operation,
                    type(error).__name__,
                )
                raise

            # Ensure circuit breaker stops further retries once tripped OPEN
            breaker.allow_request()

            delay = min(
                cfg.max_delay_seconds,
                cfg.base_delay_seconds * (2 ** (attempt - 1)),
            )
            jitter = random.uniform(0.0, min(0.25, delay * 0.2)) if delay > 0 else 0.0
            sleep_seconds = delay + jitter
            logger.warning(
                "Transient error during %s on attempt %d/%d (%s). Retrying in %.2fs...",
                operation,
                attempt,
                total_attempts,
                type(error).__name__,
                sleep_seconds,
            )
            if sleep_seconds > 0:
                sleep_fn(sleep_seconds)

    assert last_error is not None
    raise last_error
