"""Real service probes. A service that is not configured reports NOT_CONFIGURED — never fake UP."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import text
from sqlalchemy.engine import Engine

from atlas.core.config import Settings


@dataclass
class ProbeResult:
    name: str
    status: str  # UP | DOWN | NOT_CONFIGURED
    latency_ms: float | None = None
    detail: str = ""
    required: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _timed(name: str, fn, *, required: bool = False) -> ProbeResult:  # type: ignore[no-untyped-def]
    t0 = time.perf_counter()
    try:
        detail = fn() or ""
        return ProbeResult(name, "UP", round((time.perf_counter() - t0) * 1000, 2), detail, required)
    except Exception as exc:  # noqa: BLE001 - a probe must never raise
        return ProbeResult(
            name, "DOWN", round((time.perf_counter() - t0) * 1000, 2), f"{type(exc).__name__}: {exc}"[:300], required
        )


def probe_database(engine: Engine) -> ProbeResult:
    def run() -> str:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        return engine.dialect.name

    return _timed("database", run, required=True)


def probe_redis(settings: Settings) -> ProbeResult:
    if not settings.redis_url:
        return ProbeResult("redis", "NOT_CONFIGURED", detail="ATLAS_REDIS_URL unset (in-memory rate limiting)")
    import redis

    def run() -> str:
        r = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1.5, socket_timeout=1.5)  # type: ignore[arg-type]
        r.ping()
        return "PONG"

    return _timed("redis", run)


def _http_probe(name: str, url: str | None, path: str, unset_msg: str) -> ProbeResult:
    if not url:
        return ProbeResult(name, "NOT_CONFIGURED", detail=unset_msg)

    def run() -> str:
        r = httpx.get(url.rstrip("/") + path, timeout=1.5)
        if r.status_code >= 500:
            raise RuntimeError(f"HTTP {r.status_code}")
        return f"HTTP {r.status_code}"

    return _timed(name, run)


def probe_neo4j(settings: Settings) -> ProbeResult:
    # Bolt URLs are not HTTP; probe the HTTP browser port derived from the host when given as bolt://.
    url = settings.neo4j_url
    if url and url.startswith(("bolt://", "neo4j://")):
        host = urlparse(url).hostname
        url = f"http://{host}:7474"
    return _http_probe("neo4j", url, "/", "ATLAS_NEO4J_URL unset (graph served from PostgreSQL/NetworkX)")


def probe_opensearch(settings: Settings) -> ProbeResult:
    return _http_probe(
        "opensearch", settings.opensearch_url, "/", "ATLAS_OPENSEARCH_URL unset (SQL full-text fallback)"
    )


def probe_kafka(settings: Settings) -> ProbeResult:
    if not settings.kafka_bootstrap:
        return ProbeResult("kafka", "NOT_CONFIGURED", detail="ATLAS_KAFKA_BOOTSTRAP unset (in-process event bus)")
    import socket

    host, _, port = settings.kafka_bootstrap.split(",")[0].partition(":")

    def run() -> str:
        with socket.create_connection((host, int(port or 9092)), timeout=1.5):
            return "TCP connect ok"

    return _timed("kafka", run)


def run_all(engine: Engine, settings: Settings) -> list[ProbeResult]:
    return [
        probe_database(engine),
        probe_redis(settings),
        probe_neo4j(settings),
        probe_opensearch(settings),
        probe_kafka(settings),
    ]
