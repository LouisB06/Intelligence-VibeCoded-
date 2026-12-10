from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from atlas.agents import gate, orchestrator
from atlas.agents.tools import AGENTS, REGISTRY, hypothesis_status
from atlas.api.deps import DbSession, Principal, require
from atlas.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from atlas.db.models import (
    Evidence,
    Hypothesis,
    HypothesisEvidence,
    Investigation,
    InvestigationEvent,
    InvestigationMember,
    InvestigationTask,
    User,
)
from atlas.graph.service import root_of
from atlas.security.access import accessible_dataset_ids, require_dataset
from atlas.security.audit import write_audit

router = APIRouter(prefix="/investigations", tags=["investigations"])


def _get(db: DbSession, user: Principal, iid: str, owner_only: bool = False) -> Investigation:
    inv = db.get(Investigation, iid)
    member = db.get(InvestigationMember, (iid, user.id)) if inv else None
    if inv is None or not (user.role == "admin" or member):
        raise NotFoundError("investigation not found")  # existence not disclosed to non-members
    if owner_only and user.role != "admin" and member and member.role != "OWNER":
        raise PermissionDeniedError("owner only")
    return inv


def _task(t: InvestigationTask) -> dict[str, Any]:
    return {
        "id": t.id,
        "agent": t.agent,
        "tool": t.tool,
        "params": t.params,
        "status": t.status,
        "depends_on": t.depends_on,
        "attempts": t.attempts,
        "requires_approval": t.requires_approval,
        "approved_by": t.approved_by,
        "result": t.result,
        "error": t.error,
    }


def _detail(db: DbSession, inv: Investigation) -> dict[str, Any]:
    tasks = (
        db.execute(
            select(InvestigationTask).where(InvestigationTask.investigation_id == inv.id).order_by(InvestigationTask.id)
        )
        .scalars()
        .all()
    )
    return {
        "id": inv.id,
        "title": inv.title,
        "objective": inv.objective,
        "status": inv.status,
        "created_by": inv.created_by,
        "created_at": inv.created_at,
        "dataset_scope": inv.dataset_scope,
        "tasks": [_task(t) for t in tasks],
    }


class NewInvestigation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=3, max_length=255)
    objective: str = Field(min_length=3, max_length=4000)
    dataset_ids: list[str] = Field(min_length=1, max_length=10)
    subject_entity_ids: list[str] = Field(min_length=1, max_length=5)
    escalate_anomalies: bool = False


@router.post("")
def create(
    body: NewInvestigation, db: DbSession, user: Principal = Depends(require("investigation:write"))
) -> dict[str, Any]:
    for d in body.dataset_ids:
        require_dataset(db, user.id, user.role, d, "READ")
    subjects = []
    for s in body.subject_entity_ids:
        e = root_of(db, s)
        if e.dataset_id not in body.dataset_ids:
            raise NotFoundError("subject entity not found in the chosen datasets")
        subjects.append(e.id)
    inv = Investigation(title=body.title, objective=body.objective, created_by=user.id, dataset_scope=body.dataset_ids)
    db.add(inv)
    db.flush()
    db.add(InvestigationMember(investigation_id=inv.id, user_id=user.id, role="OWNER"))
    orchestrator.plan(db, inv, subjects, body.escalate_anomalies)
    gate.log(db, inv.id, "investigation.created", user.username, {"subjects": subjects, "objective": body.objective})
    write_audit(
        db,
        action="investigation.create",
        actor_id=user.id,
        actor_name=user.username,
        target_type="investigation",
        target_id=inv.id,
        detail={"datasets": body.dataset_ids},
    )
    return _detail(db, inv)


@router.get("")
def list_(db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    q = select(Investigation).order_by(Investigation.created_at.desc())
    if user.role != "admin":
        q = q.join(InvestigationMember, InvestigationMember.investigation_id == Investigation.id).where(
            InvestigationMember.user_id == user.id
        )
    return {
        "items": [
            {"id": i.id, "title": i.title, "status": i.status, "created_at": i.created_at}
            for i in db.execute(q).scalars()
        ],
        "agents": list(AGENTS),
        "tools": {
            n: {"side_effect": t.side_effect, "permission": t.permission, "agents": sorted(t.agents)}
            for n, t in REGISTRY.items()
        },
    }


@router.get("/{iid}")
def get(iid: str, db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    return _detail(db, _get(db, user, iid))


@router.post("/{iid}/start")
def start(iid: str, db: DbSession, user: Principal = Depends(require("investigation:write"))) -> dict[str, Any]:
    """Runs synchronously (deterministic tools; seconds at demo scale). Parks at approval checkpoints."""
    inv = _get(db, user, iid)
    if inv.status in ("RUNNING", "COMPLETED", "CANCELLED"):
        raise ConflictError(f"investigation is {inv.status}")
    orchestrator.run(db, inv, user.id, user.username, user.role, accessible_dataset_ids(db, user.id, user.role))
    write_audit(
        db,
        action="investigation.run",
        actor_id=user.id,
        actor_name=user.username,
        target_type="investigation",
        target_id=iid,
        detail={"status": inv.status},
    )
    return _detail(db, inv)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["APPROVE", "REJECT"]
    note: str | None = Field(None, max_length=2000)


@router.post("/{iid}/tasks/{tid}/decision")
def decision(
    iid: str, tid: str, body: Decision, db: DbSession, user: Principal = Depends(require("agent:approve"))
) -> dict[str, Any]:
    inv = _get(db, user, iid)
    orchestrator.decide(db, inv, tid, body.decision == "APPROVE", user.id, user.username, body.note)
    orchestrator.run(
        db, inv, user.id, user.username, user.role, accessible_dataset_ids(db, user.id, user.role)
    )  # resume
    return _detail(db, inv)


@router.get("/{iid}/events")
def events(
    iid: str, db: DbSession, kind: str | None = Query(None), user: Principal = Depends(require("entity:read"))
) -> dict[str, Any]:
    _get(db, user, iid)
    q = select(InvestigationEvent).where(InvestigationEvent.investigation_id == iid).order_by(InvestigationEvent.id)
    if kind:
        q = q.where(InvestigationEvent.kind == kind)
    return {
        "items": [
            {"id": e.id, "ts": e.ts, "kind": e.kind, "actor": e.actor, "payload": e.payload}
            for e in db.execute(q).scalars()
        ]
    }


@router.get("/{iid}/evidence")
def evidence(iid: str, db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    _get(db, user, iid)
    ids = gate.investigation_evidence_ids(db, iid)
    rows: list[Evidence] = (
        list(db.execute(select(Evidence).where(Evidence.id.in_(ids)).order_by(Evidence.created_at)).scalars())
        if ids
        else []
    )
    return {
        "items": [
            {"id": e.id, "kind": e.kind, "excerpt": e.excerpt, "created_by": e.created_by, "created_at": e.created_at}
            for e in rows
        ]
    }


@router.get("/{iid}/findings")
def findings(iid: str, db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    _get(db, user, iid)
    evs = (
        db.execute(
            select(InvestigationEvent).where(InvestigationEvent.investigation_id == iid).order_by(InvestigationEvent.id)
        )
        .scalars()
        .all()
    )
    summary = next(
        (
            t.result["data"]
            for t in db.execute(
                select(InvestigationTask).where(
                    InvestigationTask.investigation_id == iid, InvestigationTask.tool == "synthesis.summarise"
                )
            ).scalars()
            if t.result
        ),
        None,
    )
    hyp = db.execute(select(Hypothesis).where(Hypothesis.investigation_id == iid)).scalars().all()
    return {
        "claims": [{**e.payload, "agent": e.actor} for e in evs if e.kind == "claim.accepted"],
        "rejected": [e.payload for e in evs if e.kind == "claim.rejected"],
        "summary": summary,
        "hypotheses": [{"id": h.id, "statement": h.statement, "status": h.status} for h in hyp],
    }


class NewEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    excerpt: str = Field(min_length=3, max_length=4000)


@router.post("/{iid}/evidence")
def add_evidence(
    iid: str, body: NewEvidence, db: DbSession, user: Principal = Depends(require("investigation:write"))
) -> dict[str, Any]:
    """Analyst-authored evidence (kind ANALYST). Becomes citable inside this investigation only."""
    _get(db, user, iid)
    ev = Evidence(kind="ANALYST", excerpt=body.excerpt, created_by=f"user:{user.username}")
    db.add(ev)
    db.flush()
    gate.log(db, iid, "evidence.created", user.username, {"evidence_id": ev.id, "kind": "ANALYST"})
    return {"id": ev.id}


class NewHypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statement: str = Field(min_length=5, max_length=2000)


@router.post("/{iid}/hypotheses")
def add_hypothesis(
    iid: str, body: NewHypothesis, db: DbSession, user: Principal = Depends(require("investigation:write"))
) -> dict[str, Any]:
    _get(db, user, iid)
    h = Hypothesis(investigation_id=iid, statement=body.statement, status="INSUFFICIENT_EVIDENCE")
    db.add(h)
    db.flush()
    gate.log(db, iid, "hypothesis.created", user.username, {"hypothesis": h.id})
    return {"id": h.id, "status": h.status}


class Link(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str
    supports: bool


@router.post("/{iid}/hypotheses/{hid}/evidence")
def link(
    iid: str, hid: str, body: Link, db: DbSession, user: Principal = Depends(require("investigation:write"))
) -> dict[str, Any]:
    _get(db, user, iid)
    h = db.get(Hypothesis, hid)
    if h is None or h.investigation_id != iid:
        raise NotFoundError("hypothesis not found")
    if body.evidence_id not in gate.investigation_evidence_ids(db, iid):
        raise ConflictError("evidence was not gathered in this investigation")  # same rule as the agent gate
    row = db.get(HypothesisEvidence, (hid, body.evidence_id))
    if row is None:
        db.add(HypothesisEvidence(hypothesis_id=hid, evidence_id=body.evidence_id, supports=body.supports))
    else:
        row.supports = body.supports
    db.flush()
    h.status = hypothesis_status(db, h)
    gate.log(
        db,
        iid,
        "hypothesis.evidence_linked",
        user.username,
        {"hypothesis": hid, "evidence": body.evidence_id, "supports": body.supports, "status": h.status},
    )
    return {"id": h.id, "status": h.status}


class Member(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str


@router.post("/{iid}/members")
def add_member(
    iid: str, body: Member, db: DbSession, user: Principal = Depends(require("investigation:write"))
) -> dict[str, Any]:
    _get(db, user, iid, owner_only=True)
    if db.get(User, body.user_id) is None:
        raise NotFoundError("user not found")
    if db.get(InvestigationMember, (iid, body.user_id)) is None:
        db.add(InvestigationMember(investigation_id=iid, user_id=body.user_id, role="MEMBER"))
    write_audit(
        db,
        action="investigation.member_add",
        actor_id=user.id,
        actor_name=user.username,
        target_type="investigation",
        target_id=iid,
        detail={"user": body.user_id},
    )
    return {"ok": True}
