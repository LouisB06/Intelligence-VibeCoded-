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


@router.get("/agents")
def agents(db: DbSession, _: Principal = Depends(require("system:read"))) -> dict[str, Any]:
    """Agent behaviour from the append-only investigation event log and task table."""
    from atlas.db.models import InvestigationEvent

    ev = dict(db.execute(select(InvestigationEvent.kind, func.count()).group_by(InvestigationEvent.kind)).all())
    tasks = dict(db.execute(select(InvestigationTask.status, func.count()).group_by(InvestigationTask.status)).all())
    acc, rej = int(ev.get("claim.accepted", 0)), int(ev.get("claim.rejected", 0))
    return {
        "tasks_by_status": tasks,
        "tool_calls": int(ev.get("tool.call", 0)),
        "retries": int(ev.get("task.retry", 0)),
        "tool_denials": int(ev.get("tool.denied", 0)),
        "claims_accepted": acc,
        "claims_rejected_by_gate": rej,
        "gate_rejection_rate": round(rej / (acc + rej), 4) if acc + rej else None,
        "approvals": int(ev.get("task.approved", 0)),
        "rejections": int(ev.get("task.rejected", 0)),
    }


@router.get("/models")
def models(db: DbSession, _: Principal = Depends(require("system:read"))) -> dict[str, Any]:
    """Latest stored evaluation per (model, metric, dataset). Every row is measured against SYNTHETIC ground truth."""
    from atlas.db.models import ModelEvaluation

    latest: dict[tuple[str, str, str], Any] = {}
    for r in db.execute(select(ModelEvaluation).order_by(ModelEvaluation.computed_at, ModelEvaluation.id)).scalars():
        latest[(r.model, r.metric, r.dataset)] = r
    return {
        "basis": "evaluated against planted/synthetic ground truth; not evidence of real-world accuracy",
        "items": [
            {
                "model": r.model,
                "version": r.version,
                "metric": r.metric,
                "value": r.value,
                "dataset": r.dataset,
                "computed_at": r.computed_at,
            }
            for r in latest.values()
        ],
    }
