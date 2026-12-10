from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from atlas.api.deps import DbSession, Principal, require
from atlas.core.errors import NotFoundError
from atlas.db.models import Anomaly, DataSource, Entity, ModelEvaluation
from atlas.detect.detectors import DETECTORS
from atlas.detect.runner import run_detection
from atlas.reasoning import service as reasoning
from atlas.security.access import accessible_dataset_ids, require_dataset
from atlas.security.audit import write_audit

router = APIRouter(tags=["discovery"])
SEV_ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}


class RunBody(BaseModel):
    dataset_id: str
    methods: list[str] | None = Field(None, description=f"subset of {sorted(DETECTORS)}")


@router.post("/discovery/run")
def run(
    body: RunBody, request: Request, db: DbSession, user: Principal = Depends(require("anomaly:review"))
) -> dict[str, Any]:
    """Synchronous (seconds at demo scale, ~25 s at 120k entities). Re-running replaces still-NEW anomalies and keeps reviewed ones."""
    require_dataset(db, user.id, user.role, body.dataset_id, "WRITE")
    unknown = set(body.methods or []) - set(DETECTORS)
    if unknown:
        from atlas.core.errors import ValidationFailure

        raise ValidationFailure(f"unknown methods: {sorted(unknown)}")
    out = run_detection(db, body.dataset_id, body.methods)
    write_audit(
        db,
        action="discovery.run",
        actor_id=user.id,
        actor_name=user.username,
        target_type="dataset",
        target_id=body.dataset_id,
        detail={"created": out["created"], "methods": list(out["methods"])},
        request_id=getattr(request.state, "request_id", None),
    )
    return out


def _row(a: Anomaly, names: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "id": a.id,
        "method": a.method,
        "severity": a.severity,
        "status": a.status,
        "explanation": a.explanation,
        "entities": [{"id": e, "name": (names or {}).get(e, e)} for e in a.entities[:12]],
        "n_entities": len(a.entities),
        "observations": a.observations,
        "detected_at": a.detected_at,
        "origin": a.origin,
        "reviewed_by": a.reviewed_by,
        "note": a.note,
        "confidence": a.confidence,
        "confidence_method": a.confidence_method,
    }


@router.get("/anomalies")
def list_anomalies(
    db: DbSession,
    user: Principal = Depends(require("entity:read")),
    status: str | None = Query(None),
    method: str | None = Query(None),
    min_severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "LOW",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    allowed = accessible_dataset_ids(db, user.id, user.role)
    q = select(Anomaly)
    if status:
        q = q.where(Anomaly.status == status)
    if method:
        q = q.where(Anomaly.method == method)
    rows = [
        a
        for a in db.execute(q.order_by(Anomaly.detected_at.desc(), Anomaly.id)).scalars()
        if SEV_ORDER[a.severity] >= SEV_ORDER[min_severity]
    ]
    rows.sort(
        key=lambda a: (
            -SEV_ORDER[a.severity],
            -(a.observations[0].get("robust_z", a.observations[0].get("members", 0)) if a.observations else 0),
        )
    )
    if allowed is not None:  # anomaly visibility follows the dataset of its first entity
        first = {a.id: (a.entities[0] if a.entities else None) for a in rows}
        ds = dict(
            db.execute(
                select(Entity.id, Entity.dataset_id).where(Entity.id.in_([e for e in first.values() if e]))
            ).all()
        )
        rows = [a for a in rows if first[a.id] and ds.get(first[a.id] or "") in allowed]
    page = rows[offset : offset + limit]
    ids = {e for a in page for e in a.entities[:12]}
    names = dict(db.execute(select(Entity.id, Entity.canonical_name).where(Entity.id.in_(ids))).all()) if ids else {}
    return {"total": len(rows), "items": [_row(a, names) for a in page], "methods": sorted(DETECTORS)}


class Action(BaseModel):
    action: Literal["INVESTIGATE", "DISMISS", "ESCALATE"]
    note: str | None = Field(None, max_length=2000)


@router.post("/anomalies/{aid}/action")
def action(
    aid: str, body: Action, request: Request, db: DbSession, user: Principal = Depends(require("anomaly:review"))
) -> dict[str, Any]:
    a = db.get(Anomaly, aid)
    if a is None:
        raise NotFoundError("anomaly not found")
    if a.entities:
        e = db.get(Entity, a.entities[0])
        if e is not None:
            require_dataset(db, user.id, user.role, e.dataset_id, "WRITE")
    a.status = {"INVESTIGATE": "INVESTIGATING", "DISMISS": "DISMISSED", "ESCALATE": "ESCALATED"}[body.action]
    a.reviewed_by, a.note = user.id, body.note
    write_audit(
        db,
        action=f"anomaly.{body.action.lower()}",
        actor_id=user.id,
        actor_name=user.username,
        target_type="anomaly",
        target_id=aid,
        detail={"method": a.method, "note": body.note},
        request_id=getattr(request.state, "request_id", None),
    )
    return _row(a)


@router.get("/discovery/evaluation")
def evaluation(db: DbSession, _: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    rows = db.execute(
        select(ModelEvaluation).where(ModelEvaluation.model == "anomaly-detectors").order_by(ModelEvaluation.id)
    ).scalars()
    latest = {r.metric: r for r in rows}
    return {
        "basis": "planted anomalies in SYNTHETIC data — the generator and detectors were written together, so recall is optimistic",
        "items": [{"metric": k, **v.detail} for k, v in sorted(latest.items())],
    }


# ---------------------------------------------------------------- reasoning
@router.get("/reasoning/sources")
def sources(db: DbSession, _: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    return {
        "items": [reasoning.reliability(s) for s in db.execute(select(DataSource).order_by(DataSource.name)).scalars()]
    }


@router.get("/reasoning/relationships/{rid}/belief")
def belief(rid: str, db: DbSession, _: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    return reasoning.belief(db, rid)


class Assessment(BaseModel):
    verdict: Literal["CORRECT", "INCORRECT"]


@router.post("/reasoning/relationships/{rid}/assess")
def assess(
    rid: str,
    body: Assessment,
    request: Request,
    db: DbSession,
    user: Principal = Depends(require("investigation:write")),
) -> dict[str, Any]:
    return reasoning.assess(db, rid, body.verdict, user.id, user.username, getattr(request.state, "request_id", None))
