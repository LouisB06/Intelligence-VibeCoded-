"""Minimal thread-safe in-process metrics (counters + latency histograms)."""

from __future__ import annotations

import bisect
import threading
from dataclasses import dataclass, field
from typing import Any

BUCKETS_MS = (5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000)


@dataclass
class _Hist:
    counts: list[int] = field(default_factory=lambda: [0] * (len(BUCKETS_MS) + 1))
    total: float = 0.0
    n: int = 0
    samples: list[float] = field(default_factory=list)  # bounded reservoir for percentiles


class MetricsRegistry:
    MAX_SAMPLES = 2048

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, int] = {}
        self._hists: dict[str, _Hist] = {}

    def inc(self, name: str, by: int = 1) -> None:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + by

    def observe_ms(self, name: str, value_ms: float) -> None:
        with self._lock:
            h = self._hists.setdefault(name, _Hist())
            h.counts[bisect.bisect_left(BUCKETS_MS, value_ms)] += 1
            h.total += value_ms
            h.n += 1
            if len(h.samples) >= self.MAX_SAMPLES:
                h.samples.pop(0)
            h.samples.append(value_ms)

    @staticmethod
    def _pct(sorted_samples: list[float], q: float) -> float:
        if not sorted_samples:
            return 0.0
        idx = min(len(sorted_samples) - 1, int(round(q * (len(sorted_samples) - 1))))
        return sorted_samples[idx]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            hists: dict[str, Any] = {}
            for k, h in self._hists.items():
                s = sorted(h.samples)
                hists[k] = {
                    "count": h.n,
                    "mean_ms": h.total / h.n if h.n else 0.0,
                    "p50_ms": self._pct(s, 0.50),
                    "p95_ms": self._pct(s, 0.95),
                    "p99_ms": self._pct(s, 0.99),
                    "buckets_le_ms": dict(zip([*map(str, BUCKETS_MS), "+Inf"], h.counts, strict=True)),
                }
            return {"counters": dict(self._counters), "histograms": hists}
