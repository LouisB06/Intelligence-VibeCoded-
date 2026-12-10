from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from atlas.api.deps import DbSession, Principal, require
from atlas.db.models import IngestionJob, InvestigationTask, Outbox
from atlas.observability.probes import run_all

router = APIRouter(prefix="/observatory", tags=["observatory"])


@router.get("/services")
def services(request: Request, _: Principal = Depends(require("system:read"))) -> list[dict[str, Any]]:
    return [r.as_dict() for r in run_all(request.app.state.engine, request.app.state.settings)]


@router.get("/metrics")
def metrics(request: Request, _: Principal = Depends(require("system:read"))) -> dict[str, Any]:
    return request.app.state.metrics.snapshot()  # type: ignore[no-any-return]


@router.get("/queues")
def queues(db: DbSession, _: Principal = Depends(require("system:read"))) -> dict[str, Any]:
    """Queue depth / failures, read from the tables that back each queue (no synthetic numbers)."""

    def count(stmt: Any) -> int:
        return int(db.execute(stmt).scalar_one())

    return {
        "ingestion_jobs_queued": count(
            select(func.count()).select_from(IngestionJob).where(IngestionJob.status == "QUEUED")
        ),
        "ingestion_jobs_running": count(
            select(func.count()).select_from(IngestionJob).where(IngestionJob.status == "RUNNING")
        ),
        "ingestion_jobs_failed": count(
            select(func.count()).select_from(IngestionJob).where(IngestionJob.status == "FAILED")
        ),
        "agent_tasks_awaiting_approval": count(
            select(func.count()).select_from(InvestigationTask).where(InvestigationTask.status == "AWAITING_APPROVAL")
        ),
        "agent_tasks_failed": count(
            select(func.count()).select_from(InvestigationTask).where(InvestigationTask.status == "FAILED")
        ),
        "outbox_unprocessed": count(select(func.count()).select_from(Outbox).where(Outbox.processed_at.is_(None))),
    }
