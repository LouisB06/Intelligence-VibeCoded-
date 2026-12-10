"""Token-bucket rate limiter. In-memory by default; Redis-backed when a client is supplied."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Protocol


class RateLimiter(Protocol):
    def allow(self, key: str) -> tuple[bool, float]:
        """Return (allowed, retry_after_seconds)."""


class InMemoryRateLimiter:
    def __init__(self, per_minute: int, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.capacity = float(per_minute)
        self.rate = per_minute / 60.0
        self._clock = clock
        self._state: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, float]:
        now = self._clock()
        with self._lock:
            tokens, last = self._state.get(key, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.rate)
            if tokens >= 1.0:
                self._state[key] = (tokens - 1.0, now)
                return True, 0.0
            self._state[key] = (tokens, now)
            return False, (1.0 - tokens) / self.rate


class RedisRateLimiter:
    """Fixed-window counter in Redis (atomic INCR+EXPIRE); shared across API replicas."""

    def __init__(self, client, per_minute: int, prefix: str = "atlas:rl") -> None:  # type: ignore[no-untyped-def]
        self.client, self.limit, self.prefix = client, per_minute, prefix

    def allow(self, key: str) -> tuple[bool, float]:
        window = int(time.time() // 60)
        k = f"{self.prefix}:{key}:{window}"
        pipe = self.client.pipeline()
        pipe.incr(k)
        pipe.expire(k, 61)
        count, _ = pipe.execute()
        if count <= self.limit:
            return True, 0.0
        return False, 60.0 - (time.time() % 60)
