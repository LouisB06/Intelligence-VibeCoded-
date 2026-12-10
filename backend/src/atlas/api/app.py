"""Application factory + cross-cutting middleware."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from atlas import __version__
from atlas.api.routers import (
    audit,
    auth,
    collect,
    discovery,
    entities,
    graph,
    health,
    ingest,
    investigations,
    observatory,
    ontology,
    reports,
    resolution,
    sim,
)
from atlas.core.config import Settings, get_settings
from atlas.core.errors import AtlasError
from atlas.core.ids import new_id
from atlas.core.logging import configure_logging, get_logger
from atlas.db.models import User
from atlas.db.session import make_engine
from atlas.observability.metrics import MetricsRegistry
from atlas.ontology.service import ensure_default_ontology
from atlas.security.passwords import hash_password
from atlas.security.ratelimit import InMemoryRateLimiter, RateLimiter, RedisRateLimiter

API_PREFIX = "/api/v1"
_EXEMPT_RL = ("/api/v1/health",)


def _problem(status: int, title: str, detail: str, request_id: str | None, errors: list | None = None) -> JSONResponse:  # type: ignore[type-arg]
    body = {"type": "about:blank", "title": title, "status": status, "detail": detail, "request_id": request_id}
    if errors:
        body["errors"] = errors
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


def _route_label(request: Request) -> str:
    """Low-cardinality route label: the URL path with path-param values put back as {name}."""
    if request.scope.get("route") is None:
        return "unmatched"
    path = request.url.path
    for name, value in (request.scope.get("path_params") or {}).items():
        path = path.replace(f"/{value}", f"/{{{name}}}")
    return path


def _build_limiter(settings: Settings, per_minute: int) -> RateLimiter:
    if settings.redis_url:
        try:
            import redis

            return RedisRateLimiter(redis.Redis.from_url(settings.redis_url, socket_timeout=1), per_minute)
        except Exception:  # noqa: BLE001
            get_logger().warning("redis_rate_limiter_unavailable_falling_back")
    return InMemoryRateLimiter(per_minute)


def bootstrap(settings: Settings, factory: sessionmaker[Session]) -> None:
    """Seed the active ontology and, if configured, the first admin account."""
    with factory() as db:
        ensure_default_ontology(db)
        pw = settings.bootstrap_admin_password
        if pw is not None and db.execute(select(User).limit(1)).first() is None:
            db.add(User(username="admin", role="admin", password_hash=hash_password(pw.get_secret_value())))
            get_logger().info("bootstrap_admin_created", username="admin")
        db.commit()


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    engine = engine or make_engine(settings.database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    log = get_logger()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        bootstrap(settings, factory)
        log.info("atlas_started", version=__version__, env=settings.env)
        yield

    app = FastAPI(
        title="ATLAS API",
        version=__version__,
        description="Autonomous Temporal & Linked Analysis System. See docs/API_CONTRACTS.md.",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = factory
    app.state.metrics = MetricsRegistry()
    app.state.limiter = _build_limiter(settings, settings.rate_limit_per_minute)
    app.state.login_limiter = _build_limiter(settings, settings.login_rate_limit_per_minute)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def observe(request: Request, call_next):  # type: ignore[no-untyped-def]
        rid = request.headers.get("x-request-id") or new_id()
        request.state.request_id = rid
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=rid, method=request.method, path=request.url.path)
        client = request.client.host if request.client else "unknown"
        if not request.url.path.startswith(_EXEMPT_RL):
            ok, retry = app.state.limiter.allow(client)
            if not ok:
                app.state.metrics.inc("http.rate_limited")
                resp = _problem(429, "Rate limit exceeded", "too many requests", rid)
                resp.headers["Retry-After"] = str(max(1, int(retry)))
                return resp
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled_error")
            app.state.metrics.inc("http.5xx")
            return _problem(500, "Internal error", "unexpected server error", rid)
        ms = (time.perf_counter() - t0) * 1000
        label = _route_label(request)
        app.state.metrics.observe_ms(f"http.latency.{request.method} {label}", ms)
        app.state.metrics.inc(f"http.status.{response.status_code // 100}xx")
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        log.info("request", status=response.status_code, duration_ms=round(ms, 2))
        return response

    @app.exception_handler(AtlasError)
    async def atlas_error(request: Request, exc: AtlasError) -> JSONResponse:
        return _problem(exc.status, exc.title, exc.detail, getattr(request.state, "request_id", None), exc.errors)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errs = [{"path": ".".join(map(str, e["loc"])), "message": e["msg"], "code": e["type"]} for e in exc.errors()]
        return _problem(
            422,
            "Validation failed",
            "request did not match the schema",
            getattr(request.state, "request_id", None),
            errs,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _problem(exc.status_code, "HTTP error", str(exc.detail), getattr(request.state, "request_id", None))

    for r in (
        health.router,
        auth.router,
        ontology.router,
        observatory.router,
        audit.router,
        ingest.router,
        resolution.router,
        entities.router,
        collect.router,
        graph.router,
        discovery.router,
        investigations.router,
        sim.router,
        reports.router,
    ):
        app.include_router(r, prefix=API_PREFIX)
    return app


def app_factory() -> FastAPI:  # uvicorn --factory atlas.api.app:app_factory
    return create_app()
