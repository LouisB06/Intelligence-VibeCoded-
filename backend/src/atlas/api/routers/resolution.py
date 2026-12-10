from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from atlas.api.deps import DbSession, Principal, require
from atlas.core.errors import NotFoundError, PermissionDeniedError
from atlas.db.models import Entity, ERCandidate, ERMerge, ERRun, ModelEvaluation
from atlas.resolution import service
from atlas.security.access import accessible_dataset_ids, require_dataset
from atlas.security.audit import write_audit
from atlas.security.rbac import has_permission

router = APIRouter(prefix="/resolution", tags=["resolution"])


class RunRequest(BaseModel):
    dataset_id: str
    seed: int = 0
    store_min_posterior: float = Field(0.2, ge=0.01, le=0.99)


@router.post("/run", status_code=202)
def start_run(
    body: RunRequest,
    db: DbSession,
    bg: BackgroundTasks,
    request: Request,
    user: Principal = Depends(require("entity:resolve")),
) -> dict[str, Any]:
    require_dataset(db, user.id, user.role, body.dataset_id, "WRITE")
    run = ERRun(
        dataset_id=body.dataset_id,
        created_by=user.id,
        params={"seed": body.seed, "store_min": body.store_min_posterior},
    )
    db.add(run)
    db.flush()
    write_audit(
        db,
        action="resolution.run",
        actor_id=user.id,
        actor_name=user.username,
        target_type="er_run",
        target_id=run.id,
        detail=run.params,
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    bg.add_task(service.run_resolution_job, request.app.state.session_factory, run.id)
    return {"id": run.id, "status": run.status}


def _run_dict(r: ERRun) -> dict[str, Any]:
    return {
        "id": r.id,
        "status": r.status,
        "dataset_id": r.dataset_id,
        "created_at": r.created_at,
        "finished_at": r.finished_at,
        "params": r.params,
        "summary": r.summary,
        "error": r.error,
    }


@router.get("/runs")
def list_runs(
    db: DbSession, user: Principal = Depends(require("entity:read")), limit: int = Query(20, ge=1, le=100)
) -> dict[str, Any]:
    allowed = accessible_dataset_ids(db, user.id, user.role)
    q = select(ERRun).order_by(ERRun.created_at.desc()).limit(limit)
    if allowed is not None:
        q = q.where(ERRun.dataset_id.in_(allowed))
    return {"items": [_run_dict(r) for r in db.execute(q).scalars()]}


@router.get("/runs/{run_id}")
def get_run(run_id: str, db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    r = db.get(ERRun, run_id)
    if r is None:
        raise NotFoundError("run not found")
    require_dataset(db, user.id, user.role, r.dataset_id)
    return _run_dict(r)


def _ent(e: Entity | None) -> dict[str, Any] | None:
    if e is None:
        return None
    return {
        "id": e.id,
        "type": e.entity_type,
        "name": e.canonical_name,
        "attributes": e.attributes,
        "origin": e.origin,
        "epistemic_status": e.epistemic_status,
        "dataset_id": e.dataset_id,
        "merged_into_id": e.merged_into_id,
    }


def _cand(db: DbSession, c: ERCandidate, detail: bool) -> dict[str, Any]:
    a, b = db.get(Entity, c.entity_a_id), db.get(Entity, c.entity_b_id)
    out: dict[str, Any] = {
        "id": c.id,
        "status": c.status,
        "posterior": c.posterior,
        "score": c.score,
        "model_version": c.model_version,
        "a": _ent(a),
        "b": _ent(b),
        "decided_by": c.decided_by,
        "decided_at": c.decided_at,
        "decision_note": c.decision_note,
    }
    if detail:
        out["explanation"] = c.explanation
    else:
        out["summary"] = (c.explanation or {}).get("summary")
    return out


@router.get("/candidates")
def list_candidates(
    db: DbSession,
    user: Principal = Depends(require("entity:read")),
    status: str = Query("PENDING"),
    min_posterior: float = Query(0.0, ge=0, le=1),
    dataset_id: str | None = None,
    limit: int = Query(25, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    allowed = accessible_dataset_ids(db, user.id, user.role)
    q = (
        select(ERCandidate)
        .join(Entity, Entity.id == ERCandidate.entity_a_id)
        .where(ERCandidate.posterior >= min_posterior)
    )
    if status != "ALL":
        q = q.where(ERCandidate.status == status)
    if dataset_id:
        q = q.where(Entity.dataset_id == dataset_id)
    if allowed is not None:
        q = q.where(Entity.dataset_id.in_(allowed))
    rows = (
        db.execute(q.order_by(ERCandidate.posterior.desc(), ERCandidate.id).limit(limit).offset(offset)).scalars().all()
    )
    return {"items": [_cand(db, c, False) for c in rows], "limit": limit, "offset": offset}


def _get_cand(db: DbSession, user: Principal, cid: str) -> ERCandidate:
    c = db.get(ERCandidate, cid)
    if c is None:
        raise NotFoundError("candidate not found")
    a = db.get(Entity, c.entity_a_id)
    if a is not None:
        require_dataset(db, user.id, user.role, a.dataset_id)
    return c


@router.get("/candidates/{cid}")
def get_candidate(cid: str, db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    return _cand(db, _get_cand(db, user, cid), True)


class Decision(BaseModel):
    decision: Literal["CONFIRM", "REJECT", "DEFER"]
    note: str | None = Field(None, max_length=2000)


@router.post("/candidates/{cid}/decision")
def decide(
    cid: str, body: Decision, db: DbSession, request: Request, user: Principal = Depends(require("entity:resolve"))
) -> dict[str, Any]:
    if body.decision == "CONFIRM" and not has_permission(user.role, "entity:merge:approve"):
        raise PermissionDeniedError("confirming a merge requires permission 'entity:merge:approve'")
    c = _get_cand(db, user, cid)
    merge = service.decide(db, c, body.decision, user.id, body.note)
    write_audit(
        db,
        action=f"resolution.{body.decision.lower()}",
        actor_id=user.id,
        actor_name=user.username,
        target_type="er_candidate",
        target_id=c.id,
        detail={"merge_id": merge.id if merge else None, "posterior": c.posterior},
        request_id=getattr(request.state, "request_id", None),
    )
    return {"candidate": _cand(db, c, False), "merge_id": merge.id if merge else None}


@router.post("/merges/{mid}/revert")
def revert(
    mid: str, db: DbSession, request: Request, user: Principal = Depends(require("entity:merge:approve"))
) -> dict[str, Any]:
    m = db.get(ERMerge, mid)
    if m is None:
        raise NotFoundError("merge not found")
    e = db.get(Entity, m.survivor_id)
    if e is not None:
        require_dataset(db, user.id, user.role, e.dataset_id, "WRITE")
    service.revert_merge(db, mid, user.id)
    write_audit(
        db,
        action="resolution.revert",
        actor_id=user.id,
        actor_name=user.username,
        target_type="er_merge",
        target_id=mid,
        request_id=getattr(request.state, "request_id", None),
    )
    return {"id": mid, "reverted": True}


@router.get("/metrics")
def metrics(db: DbSession, _: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    """Latest stored evaluation metrics (vs SYNTHETIC ground truth only — real data has no ground truth)."""
    rows = db.execute(
        select(ModelEvaluation).where(ModelEvaluation.model == service.MODEL_NAME).order_by(ModelEvaluation.id)
    ).scalars()
    latest: dict[str, ModelEvaluation] = {}
    for r in rows:
        if r.dataset == "synthetic-truth":
            latest[r.metric] = r
    return {
        "basis": "synthetic ground truth",
        "metrics": [{"metric": k, "value": v.value, "model_version": v.version} for k, v in sorted(latest.items())],
    }
