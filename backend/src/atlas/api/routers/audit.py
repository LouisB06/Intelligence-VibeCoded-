from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from atlas.api.deps import DbSession, Principal, require
from atlas.db.models import AuditLog
from atlas.security.audit import verify_chain

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("")
def list_audit(
    db: DbSession,
    limit: int = Query(50, ge=1, le=200),
    before_id: int | None = None,
    action: str | None = Query(None, max_length=64),
    _: Principal = Depends(require("audit:read")),
) -> dict[str, Any]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if before_id is not None:
        stmt = stmt.where(AuditLog.id < before_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    rows = list(db.execute(stmt).scalars())
    return {
        "items": [
            {
                "id": r.id,
                "ts": r.ts,
                "actor": r.actor_name,
                "action": r.action,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "detail": r.detail,
                "request_id": r.request_id,
                "hash": r.hash,
            }
            for r in rows
        ],
        "next_before_id": rows[-1].id if len(rows) == limit else None,
    }


@router.get("/verify")
def verify(db: DbSession, _: Principal = Depends(require("audit:read"))) -> dict[str, Any]:
    r = verify_chain(db)
    return {"ok": r.ok, "entries_checked": r.checked, "first_bad_id": r.first_bad_id, "reason": r.reason}
