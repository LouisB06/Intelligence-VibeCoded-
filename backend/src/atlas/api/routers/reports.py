from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse

from atlas.api.deps import DbSession, Principal, require
from atlas.core.errors import NotFoundError
from atlas.db.models import Investigation, InvestigationMember, Report
from atlas.reports import service
from atlas.security.audit import write_audit

router = APIRouter(tags=["reports"])


def _member(db: DbSession, user: Principal, iid: str) -> Investigation:
    inv = db.get(Investigation, iid)
    is_member = db.get(InvestigationMember, (iid, user.id)) is not None
    if inv is None or not (user.role == "admin" or is_member):
        raise NotFoundError("investigation not found")
    return inv


@router.post("/investigations/{iid}/report")
def create(iid: str, db: DbSession, user: Principal = Depends(require("investigation:write"))) -> dict[str, Any]:
    r = service.generate(db, _member(db, user, iid))
    write_audit(
        db,
        action="report.generate",
        actor_id=user.id,
        actor_name=user.username,
        target_type="report",
        target_id=r.id,
        detail={"hash": r.content_hash},
    )
    return {
        "id": r.id,
        "content_hash": r.content_hash,
        "inputs_hash": r.inputs_hash,
        "generator_version": r.generator_version,
        "content": r.content,
    }


@router.get("/reports/{rid}", response_model=None)
def get(
    rid: str,
    db: DbSession,
    user: Principal = Depends(require("entity:read")),
    format: Literal["json", "md"] = Query("json"),
) -> Any:
    r = db.get(Report, rid)
    if r is None:
        raise NotFoundError("report not found")
    _member(db, user, r.investigation_id)
    if format == "md":
        return PlainTextResponse(service.markdown(r), media_type="text/markdown")
    return {
        "id": r.id,
        "content_hash": r.content_hash,
        "inputs_hash": r.inputs_hash,
        "generator_version": r.generator_version,
        "generated_at": r.generated_at,
        "content": r.content,
    }
