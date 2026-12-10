"""Hash-chained, append-only audit log."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.core.ids import utcnow
from atlas.db.models import AuditLog

GENESIS = "0" * 64


def _canonical(entry: dict[str, Any]) -> str:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(prev_hash: str, entry: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + _canonical(entry)).encode()).hexdigest()


def _entry_dict(
    ts: datetime,
    actor_id: str | None,
    actor_name: str | None,
    action: str,
    target_type: str | None,
    target_id: str | None,
    detail: dict[str, Any],
    request_id: str | None,
) -> dict[str, Any]:
    return {
        "ts": ts.isoformat(),
        "actor_id": actor_id,
        "actor_name": actor_name,
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "detail": detail,
        "request_id": request_id,
    }


def write_audit(
    db: Session,
    *,
    action: str,
    actor_id: str | None = None,
    actor_name: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    detail: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> AuditLog:
    """Append an entry. Serialised by selecting the chain head FOR UPDATE where supported."""
    head = db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(1).with_for_update()).scalar_one_or_none()
    prev = head.hash if head else GENESIS
    ts = utcnow()
    detail = detail or {}
    h = compute_hash(prev, _entry_dict(ts, actor_id, actor_name, action, target_type, target_id, detail, request_id))
    row = AuditLog(
        ts=ts,
        actor_id=actor_id,
        actor_name=actor_name,
        action=action,
        target_type=target_type,
        target_id=target_id,
        detail=detail,
        request_id=request_id,
        prev_hash=prev,
        hash=h,
    )
    db.add(row)
    db.flush()
    return row


@dataclass(frozen=True)
class ChainVerification:
    ok: bool
    checked: int
    first_bad_id: int | None = None
    reason: str | None = None


def verify_chain(db: Session) -> ChainVerification:
    prev = GENESIS
    n = 0
    for row in db.execute(select(AuditLog).order_by(AuditLog.id)).scalars():
        entry = _entry_dict(
            row.ts, row.actor_id, row.actor_name, row.action, row.target_type, row.target_id, row.detail, row.request_id
        )
        if row.prev_hash != prev:
            return ChainVerification(False, n, row.id, "prev_hash does not match preceding entry")
        if compute_hash(prev, entry) != row.hash:
            return ChainVerification(False, n, row.id, "entry content does not match its hash")
        prev = row.hash
        n += 1
    return ChainVerification(True, n)
