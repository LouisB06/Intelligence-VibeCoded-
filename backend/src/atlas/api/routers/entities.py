from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from atlas.api.deps import DbSession, Principal, require
from atlas.core.errors import NotFoundError
from atlas.db.models import DataSource, Entity, EntityMention, RawRecord
from atlas.security.access import accessible_dataset_ids, require_dataset

router = APIRouter(tags=["entities"])


def _row(e: Entity) -> dict[str, Any]:
    return {
        "id": e.id,
        "type": e.entity_type,
        "name": e.canonical_name,
        "origin": e.origin,
        "epistemic_status": e.epistemic_status,
        "dataset_id": e.dataset_id,
        "merged_into_id": e.merged_into_id,
    }


@router.get("/entities")
def search(
    db: DbSession,
    user: Principal = Depends(require("entity:read")),
    q: str | None = Query(None, max_length=200),
    type: str | None = Query(None, max_length=32),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    allowed = accessible_dataset_ids(db, user.id, user.role)
    stmt = select(Entity).where(Entity.merged_into_id.is_(None))
    if allowed is not None:
        stmt = stmt.where(Entity.dataset_id.in_(allowed))
    if type:
        stmt = stmt.where(Entity.entity_type == type)
    if q:
        like = "%" + q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(func.lower(Entity.canonical_name).like(like, escape="\\"))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(Entity.canonical_name, Entity.id).limit(limit).offset(offset)).scalars()
    return {"total": total, "items": [_row(e) for e in rows], "limit": limit, "offset": offset}


@router.get("/entities/{entity_id}")
def get_entity(entity_id: str, db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    e = db.get(Entity, entity_id)
    if e is None:
        raise NotFoundError("entity not found")
    require_dataset(db, user.id, user.role, e.dataset_id)
    out = _row(e)
    out["attributes"] = e.attributes
    out["merged_from"] = [x.id for x in db.execute(select(Entity).where(Entity.merged_into_id == e.id)).scalars()]
    return out


@router.get("/entities/{entity_id}/provenance")
def provenance(entity_id: str, db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    """Every raw source record this entity was built from (and, for merged survivors, its merged-in records)."""
    e = db.get(Entity, entity_id)
    if e is None:
        raise NotFoundError("entity not found")
    require_dataset(db, user.id, user.role, e.dataset_id)
    ids = [entity_id] + [x for (x,) in db.execute(select(Entity.id).where(Entity.merged_into_id == entity_id))]
    q = (
        select(EntityMention, RawRecord, DataSource.name)
        .join(RawRecord, RawRecord.id == EntityMention.raw_record_id)
        .join(DataSource, DataSource.id == RawRecord.source_id)
        .where(EntityMention.entity_id.in_(ids))
        .limit(200)
    )
    items = [
        {
            "entity_id": m.entity_id,
            "source": sname,
            "external_id": r.external_id,
            "ingested_at": r.ingested_at,
            "content_hash": r.content_hash,
            "raw_record_id": r.id,
        }
        for m, r, sname in db.execute(q)
    ]
    return {"entity_id": entity_id, "origin": e.origin, "records": items}
