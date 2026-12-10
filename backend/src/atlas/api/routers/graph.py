from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from atlas.api.deps import DbSession, Principal, require
from atlas.core.errors import NotFoundError
from atlas.db.models import Entity, Relationship
from atlas.graph import service as g
from atlas.security.access import accessible_dataset_ids, require_dataset
from atlas.security.audit import write_audit

router = APIRouter(tags=["graph"])


def _view(
    db: DbSession, user: Principal, valid_at: datetime | None, known_at: datetime | None, types: str | None
) -> g.View:
    allowed = accessible_dataset_ids(db, user.id, user.role)
    return g.View(
        valid_at=valid_at,
        known_at=known_at,
        rel_types=frozenset(t for t in (types or "").split(",") if t) or None,
        datasets=None if allowed is None else frozenset(allowed),
    )


def _payload(sg: g.Subgraph, view: g.View) -> dict[str, Any]:
    return {
        "nodes": list(sg.nodes.values()),
        "edges": list(sg.edges.values()),
        "truncated": sg.truncated,
        "view": {"valid_at": view.valid_at, "known_at": view.known_at, "rel_types": sorted(view.rel_types or [])},
    }


@router.get("/graph/neighbourhood")
def neighbourhood(
    db: DbSession,
    entity_id: str,
    depth: int = Query(1, ge=0, le=g.MAX_DEPTH),
    valid_at: datetime | None = None,
    known_at: datetime | None = None,
    types: str | None = Query(None, max_length=200),
    user: Principal = Depends(require("entity:read")),
) -> dict[str, Any]:
    v = _view(db, user, valid_at, known_at, types)
    return _payload(g.neighbourhood(db, entity_id, depth, v), v)


@router.get("/graph/path")
def path(
    db: DbSession,
    source: str,
    target: str,
    max_depth: int = Query(6, ge=1, le=8),
    valid_at: datetime | None = None,
    known_at: datetime | None = None,
    types: str | None = Query(None, max_length=200),
    user: Principal = Depends(require("entity:read")),
) -> dict[str, Any]:
    return g.shortest_path(db, source, target, _view(db, user, valid_at, known_at, types), max_depth)


@router.get("/graph/diff")
def diff(
    db: DbSession,
    entity_id: str,
    depth: int = Query(1, ge=0, le=g.MAX_DEPTH),
    axis: str = Query("valid", pattern="^(valid|known)$"),
    t1: datetime = Query(...),
    t2: datetime = Query(...),
    valid_at: datetime | None = None,
    known_at: datetime | None = None,
    user: Principal = Depends(require("entity:read")),
) -> dict[str, Any]:
    """What changed between two moments on one axis (valid = in the world, known = in our beliefs), holding the other fixed."""
    if axis == "valid":
        a, b = _view(db, user, t1, known_at, None), _view(db, user, t2, known_at, None)
    else:
        a, b = _view(db, user, valid_at, t1, None), _view(db, user, valid_at, t2, None)
    return g.diff(db, entity_id, depth, a, b)


@router.get("/graph/timeline/{entity_id}")
def timeline(entity_id: str, db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    allowed = accessible_dataset_ids(db, user.id, user.role)
    return {
        "entity_id": entity_id,
        "versions": g.timeline(db, entity_id, None if allowed is None else frozenset(allowed)),
    }


class Correction(BaseModel):
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    properties: dict[str, Any] | None = None
    epistemic_status: str | None = Field(None, pattern="^(VERIFIED|INFERRED|HYPOTHESIS|UNKNOWN)$")
    reason: str = Field(min_length=3, max_length=2000)


def _rel(db: DbSession, user: Principal, rid: str) -> Relationship:
    r = db.get(Relationship, rid)
    if r is None:
        raise NotFoundError("relationship not found")
    require_dataset(db, user.id, user.role, r.dataset_id, "WRITE")
    return r


@router.post("/graph/relationships/{rid}/supersede")
def supersede(
    rid: str,
    body: Correction,
    request: Request,
    db: DbSession,
    user: Principal = Depends(require("investigation:write")),
) -> dict[str, Any]:
    """Analyst correction. The old version is kept (its transaction time is closed); history stays reconstructable."""
    _rel(db, user, rid)
    changes = body.model_dump(exclude_unset=True, exclude={"reason"})
    new = g.supersede(db, rid, changes=changes, user_id=user.id)
    write_audit(
        db,
        action="graph.supersede",
        actor_id=user.id,
        actor_name=user.username,
        target_type="relationship",
        target_id=rid,
        detail={"new_id": new.id, "changes": list(changes), "reason": body.reason},
        request_id=getattr(request.state, "request_id", None),
    )
    return {"old_id": rid, "new_id": new.id}


class Retraction(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


@router.post("/graph/relationships/{rid}/retract")
def retract(
    rid: str,
    body: Retraction,
    request: Request,
    db: DbSession,
    user: Principal = Depends(require("investigation:write")),
) -> dict[str, Any]:
    _rel(db, user, rid)
    g.retract(db, rid)
    write_audit(
        db,
        action="graph.retract",
        actor_id=user.id,
        actor_name=user.username,
        target_type="relationship",
        target_id=rid,
        detail={"reason": body.reason},
        request_id=getattr(request.state, "request_id", None),
    )
    return {"id": rid, "retracted": True}


@router.get("/graph/stats")
def stats(db: DbSession, user: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    allowed = accessible_dataset_ids(db, user.id, user.role)
    eq = select(Entity.entity_type, func.count()).where(Entity.merged_into_id.is_(None)).group_by(Entity.entity_type)
    rq = (
        select(Relationship.rel_type, func.count())
        .where(Relationship.superseded_at.is_(None))
        .group_by(Relationship.rel_type)
    )
    if allowed is not None:
        eq, rq = eq.where(Entity.dataset_id.in_(allowed)), rq.where(Relationship.dataset_id.in_(allowed))
    return {"entities_by_type": dict(db.execute(eq).all()), "current_relationships_by_type": dict(db.execute(rq).all())}


@router.get("/graph/hubs")
def hubs(
    db: DbSession, limit: int = Query(15, ge=1, le=50), user: Principal = Depends(require("entity:read"))
) -> dict[str, Any]:
    """Most-connected entities by current relationship count — a navigation aid for starting an exploration (not an anomaly score)."""
    allowed = accessible_dataset_ids(db, user.id, user.role)
    cnt = func.count().label("n")
    sub = select(Relationship.source_entity_id.label("eid")).where(Relationship.superseded_at.is_(None))
    sub2 = select(Relationship.target_entity_id.label("eid")).where(Relationship.superseded_at.is_(None))
    if allowed is not None:
        sub, sub2 = sub.where(Relationship.dataset_id.in_(allowed)), sub2.where(Relationship.dataset_id.in_(allowed))
    u = sub.union_all(sub2).subquery()
    q = (
        select(Entity.id, Entity.canonical_name, Entity.entity_type, Entity.origin, cnt)
        .join(u, u.c.eid == Entity.id)
        .where(Entity.merged_into_id.is_(None))
        .group_by(Entity.id)
        .order_by(cnt.desc())
        .limit(limit)
    )
    return {"items": [{"id": i, "name": n, "type": t, "origin": o, "degree": c} for i, n, t, o, c in db.execute(q)]}


@router.get("/map/features")
def map_features(
    db: DbSession, limit: int = Query(5000, ge=1, le=20000), user: Principal = Depends(require("entity:read"))
) -> dict[str, Any]:
    """GeoJSON of Location entities that carry latitude/longitude. Only coordinates present in the data are returned."""
    allowed = accessible_dataset_ids(db, user.id, user.role)
    q = select(Entity).where(Entity.entity_type == "Location", Entity.merged_into_id.is_(None)).limit(limit)
    if allowed is not None:
        q = q.where(Entity.dataset_id.in_(allowed))
    feats = []
    for e in db.execute(q).scalars():
        a = e.attributes or {}
        lat, lon = a.get("latitude"), a.get("longitude")
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and -90 <= lat <= 90 and -180 <= lon <= 180:
            feats.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    "properties": {
                        "id": e.id,
                        "name": e.canonical_name,
                        "origin": e.origin,
                        "country": a.get("country"),
                    },
                }
            )
    return {"type": "FeatureCollection", "features": feats}
