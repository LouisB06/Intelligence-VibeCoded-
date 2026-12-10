from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from atlas import __version__
from atlas.observability.probes import run_all

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
def live() -> dict[str, str]:
    return {"status": "alive", "version": __version__}


@router.get("/ready")
def ready(request: Request) -> JSONResponse:
    results = run_all(request.app.state.engine, request.app.state.settings)
    ok = all(r.status == "UP" for r in results if r.required)
    return JSONResponse(
        {"status": "ready" if ok else "not_ready", "checks": [r.as_dict() for r in results]},
        status_code=200 if ok else 503,
    )
