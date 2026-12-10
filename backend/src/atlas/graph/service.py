"""Bitemporal graph queries on PostgreSQL (the system of record; ADR-0001). No Neo4j projection exists yet.

Two time axes (docs/ARCHITECTURE.md):
  valid time       — when the fact was true in the world        (valid_from .. valid_to; NULL = unbounded)
  transaction time — when ATLAS believed it                      (recorded_at .. superseded_at; NULL superseded = still believed)

A relationship row is *visible* at (valid_at, known_at) iff
  recorded_at <= known_at AND (superseded_at IS NULL OR superseded_at > known_at)      -- what we believed then
  AND (valid_from IS NULL OR valid_from <= valid_at) AND (valid_to IS NULL OR valid_to >= valid_at)   -- true then
`valid_at=None` disables the valid-time filter ("at any time"). `known_at=None` means "now" (current beliefs).
Merged entities are collapsed onto their root: edges of every cluster member attach to the root node.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from atlas.core.errors import ConflictError, NotFoundError, ValidationFailure
from atlas.core.ids import utcnow
from atlas.db.models import Entity, Relationship

MAX_DEPTH = 4
MAX_NODES = 400
MAX_EDGES = 1500


@dataclass(frozen=True)
class View:
    valid_at: datetime | None = None
    known_at: datetime | None = None  # None = now
    rel_types: frozenset[str] | None = None
    datasets: frozenset[str] | None = None  # None = unrestricted (admin)


def visible_clause(view: View):  # type: ignore[no-untyped-def]
    k = view.known_at
    clauses: list[Any] = []
    if k is None:
        clauses.append(Relationship.superseded_at.is_(None))
    else:
        clauses += [
            Relationship.recorded_at <= k,
            or_(Relationship.superseded_at.is_(None), Relationship.superseded_at > k),
        ]
    v = view.valid_at
    if v is not None:
        clauses += [
            or_(Relationship.valid_from.is_(None), Relationship.valid_from <= v),
            or_(Relationship.valid_to.is_(None), Relationship.valid_to >= v),
        ]
    if view.rel_types:
        clauses.append(Relationship.rel_type.in_(view.rel_types))
    if view.datasets is not None:
        clauses.append(Relationship.dataset_id.in_(view.datasets))
    return and_(*clauses)


def root_of(db: Session, entity_id: str) -> Entity:
    e = db.get(Entity, entity_id)
    if e is None:
        raise NotFoundError("entity not found")
    seen = {e.id}
    while e.merged_into_id and e.merged_into_id not in seen:
        nxt = db.get(Entity, e.merged_into_id)
        if nxt is None:
            break
        seen.add(nxt.id)
        e = nxt
    return e


class Clusters:
    """Lazy root/member lookup so merged duplicates behave as one node."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self._root: dict[str, str] = {}
        self._members: dict[str, set[str]] = {}

    def members(self, root_id: str) -> set[str]:
        if root_id in self._members:
            return self._members[root_id]
        out, frontier = {root_id}, {root_id}
        while frontier:
            rows = self.db.execute(select(Entity.id).where(Entity.merged_into_id.in_(frontier))).scalars().all()
            frontier = {r for r in rows if r not in out}
            out |= frontier
        for m in out:
            self._root[m] = root_id
        self._members[root_id] = out
        return out

    def root(self, entity_id: str) -> str:
        if entity_id not in self._root:
            self._root[entity_id] = root_of(self.db, entity_id).id
        return self._root[entity_id]

    def prefetch_members(self, roots: list[str]) -> None:
        """Members of many roots with one query per merge-depth (instead of one per root)."""
        todo = [r for r in roots if r not in self._members]
        if not todo:
            return
        owner = {r: r for r in todo}  # entity id -> the root whose cluster it belongs to
        frontier = set(todo)
        while frontier:
            rows = self.db.execute(
                select(Entity.id, Entity.merged_into_id).where(Entity.merged_into_id.in_(frontier))
            ).all()
            frontier = set()
            for eid, parent in rows:
                if eid not in owner and parent is not None:
                    owner[eid] = owner[parent]
                    frontier.add(eid)
        for r in todo:
            self._members[r] = {e for e, o in owner.items() if o == r}
            for m in self._members[r]:
                self._root[m] = r

    def prefetch_roots(self, ids: set[str]) -> None:
        todo = [i for i in ids if i not in self._root]
        if not todo:
            return
        for eid, parent in self.db.execute(select(Entity.id, Entity.merged_into_id).where(Entity.id.in_(todo))).all():
            self._root[eid] = eid if parent is None else root_of(self.db, eid).id


@dataclass
class Subgraph:
    nodes: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: dict[str, dict[str, Any]] = field(default_factory=dict)
    truncated: bool = False


def _edge(r: Relationship, src: str, dst: str) -> dict[str, Any]:
    return {
        "id": r.id,
        "type": r.rel_type,
        "source": src,
        "target": dst,
        "valid_from": r.valid_from,
        "valid_to": r.valid_to,
        "recorded_at": r.recorded_at,
        "superseded_at": r.superseded_at,
        "confidence": r.confidence,
        "confidence_method": r.confidence_method,
        "epistemic_status": r.epistemic_status,
        "origin": r.origin,
        "properties": r.properties,
    }


def _node(e: Entity) -> dict[str, Any]:
    return {
        "id": e.id,
        "type": e.entity_type,
        "name": e.canonical_name,
        "origin": e.origin,
        "epistemic_status": e.epistemic_status,
        "dataset_id": e.dataset_id,
    }


def _allowed(e: Entity, view: View) -> bool:
    return view.datasets is None or e.dataset_id in view.datasets


def _step(db: Session, cl: Clusters, root_id: str, view: View) -> list[tuple[Relationship, str, str]]:
    """Visible relationships touching the cluster of root_id, as (rel, source_root, target_root)."""
    mem = cl.members(root_id)
    rows = db.execute(
        select(Relationship).where(
            visible_clause(view), or_(Relationship.source_entity_id.in_(mem), Relationship.target_entity_id.in_(mem))
        )
    ).scalars()
    return [(r, cl.root(r.source_entity_id), cl.root(r.target_entity_id)) for r in rows]


def _step_many(db: Session, cl: Clusters, roots: list[str], view: View) -> list[tuple[Relationship, str, str]]:
    """One level of expansion for many cluster roots at once: 2–3 queries per level, not per node."""
    cl.prefetch_members(roots)
    mem: set[str] = set()
    for r in roots:
        mem |= cl.members(r)
    rows = list(
        db.execute(
            select(Relationship)
            .where(
                visible_clause(view),
                or_(Relationship.source_entity_id.in_(mem), Relationship.target_entity_id.in_(mem)),
            )
            .order_by(Relationship.id)
        ).scalars()
    )
    cl.prefetch_roots({x for r in rows for x in (r.source_entity_id, r.target_entity_id)})
    return [(r, cl.root(r.source_entity_id), cl.root(r.target_entity_id)) for r in rows]


def _entities(db: Session, ids: set[str]) -> dict[str, Entity]:
    return {e.id: e for e in db.execute(select(Entity).where(Entity.id.in_(ids))).scalars()} if ids else {}


def neighbourhood(db: Session, start_id: str, depth: int, view: View, max_nodes: int = MAX_NODES) -> Subgraph:
    if not 0 <= depth <= MAX_DEPTH:
        raise ValidationFailure(f"depth must be between 0 and {MAX_DEPTH}")
    cl = Clusters(db)
    start = root_of(db, start_id)
    if not _allowed(start, view):
        raise NotFoundError("entity not found")
    g = Subgraph()
    g.nodes[start.id] = _node(start) | {"depth": 0}
    seen = {start.id}
    level = [start.id]
    for d in range(depth):
        if not level:
            break
        in_level = set(level)
        rows = _step_many(db, cl, level, view)
        ents = _entities(db, {o for _, a, b in rows for o in (a, b)} - seen)
        nxt: list[str] = []
        for r, s_, t_ in rows:
            for cur in {s_, t_} & in_level:
                other = t_ if s_ == cur else s_
                if other not in seen:
                    oe = ents.get(other)
                    if oe is None or not _allowed(oe, view):
                        continue
                    if len(g.nodes) >= max_nodes:
                        g.truncated = True
                        continue
                    seen.add(other)
                    g.nodes[other] = _node(oe) | {"depth": d + 1}
                    nxt.append(other)
                if other in g.nodes and len(g.edges) < MAX_EDGES:
                    g.edges[r.id] = _edge(r, s_, t_)
                elif other in g.nodes:
                    g.truncated = True
        level = nxt
    return g


def shortest_path(
    db: Session, a_id: str, b_id: str, view: View, max_depth: int = 6, max_explored: int = 20_000
) -> dict[str, Any]:
    cl = Clusters(db)
    a, b = root_of(db, a_id), root_of(db, b_id)
    for e in (a, b):
        if not _allowed(e, view):
            raise NotFoundError("entity not found")
    if a.id == b.id:
        return {"found": True, "length": 0, "nodes": [_node(a)], "edges": []}
    prev: dict[str, tuple[str, Relationship, str, str]] = {}
    seen = {a.id}
    level = [a.id]
    explored = 0
    for _ in range(max_depth):
        if not level:
            break
        explored += len(level)
        if explored > max_explored:
            return {"found": False, "reason": "search limit reached", "explored": explored}
        in_level = set(level)
        rows = _step_many(db, cl, level, view)
        ents = _entities(db, {o for _, x, y in rows for o in (x, y)} - seen)
        nxt: list[str] = []
        for r, s_, t_ in rows:
            for cur in {s_, t_} & in_level:
                other = t_ if s_ == cur else s_
                if other in seen:
                    continue
                oe = ents.get(other)
                if oe is None or not _allowed(oe, view):
                    continue
                seen.add(other)
                prev[other] = (cur, r, s_, t_)
                nxt.append(other)
        if b.id in prev:
            chain: list[str] = [b.id]
            edges = []
            x = b.id
            while x != a.id:
                p, rel, s2, t2 = prev[x]
                edges.append(_edge(rel, s2, t2))
                chain.append(p)
                x = p
            chain.reverse()
            edges.reverse()
            found = _entities(db, set(chain))
            return {
                "found": True,
                "length": len(edges),
                "nodes": [_node(found[i]) for i in chain if i in found],
                "edges": edges,
            }
        level = nxt
    return {"found": False, "reason": f"no path within {max_depth} hops under this view", "explored": explored}


def timeline(db: Session, entity_id: str, datasets: frozenset[str] | None) -> list[dict[str, Any]]:
    """Every version of every relationship touching the entity's cluster — including superseded ones (full bitemporal history)."""
    cl = Clusters(db)
    root = root_of(db, entity_id)
    if datasets is not None and root.dataset_id not in datasets:
        raise NotFoundError("entity not found")
    mem = cl.members(root.id)
    q = select(Relationship).where(or_(Relationship.source_entity_id.in_(mem), Relationship.target_entity_id.in_(mem)))
    if datasets is not None:
        q = q.where(Relationship.dataset_id.in_(datasets))
    rows = db.execute(q.order_by(Relationship.recorded_at, Relationship.id)).scalars().all()
    return [
        _edge(r, cl.root(r.source_entity_id), cl.root(r.target_entity_id))
        | {"supersedes_id": r.supersedes_id, "current": r.superseded_at is None}
        for r in rows
    ]


def diff(db: Session, start_id: str, depth: int, view_a: View, view_b: View) -> dict[str, Any]:
    ga, gb = neighbourhood(db, start_id, depth, view_a), neighbourhood(db, start_id, depth, view_b)
    added = [gb.edges[i] for i in gb.edges.keys() - ga.edges.keys()]
    removed = [ga.edges[i] for i in ga.edges.keys() - gb.edges.keys()]
    return {
        "added_edges": added,
        "removed_edges": removed,
        "added_nodes": [gb.nodes[i] for i in gb.nodes.keys() - ga.nodes.keys()],
        "removed_nodes": [ga.nodes[i] for i in ga.nodes.keys() - gb.nodes.keys()],
        "truncated": ga.truncated or gb.truncated,
    }


# ------------------------------------------------------------------ bitemporal writes (never UPDATE history in place)
def supersede(
    db: Session, rel_id: str, *, changes: dict[str, Any], user_id: str, now: datetime | None = None
) -> Relationship:
    """Correct a relationship: close the old row's transaction time and insert a new version. Old row is kept."""
    old = db.get(Relationship, rel_id)
    if old is None:
        raise NotFoundError("relationship not found")
    if old.superseded_at is not None:
        raise ConflictError("relationship version is already superseded; correct the current version")
    now = now or utcnow()
    allowed = {"valid_from", "valid_to", "properties", "epistemic_status"}
    bad = set(changes) - allowed
    if bad:
        raise ValidationFailure(f"cannot change {sorted(bad)}")
    new = Relationship(
        rel_type=old.rel_type,
        source_entity_id=old.source_entity_id,
        target_entity_id=old.target_entity_id,
        properties=changes.get("properties", old.properties),
        valid_from=changes.get("valid_from", old.valid_from),
        valid_to=changes.get("valid_to", old.valid_to),
        recorded_at=now,
        supersedes_id=old.id,
        confidence=old.confidence,
        confidence_method=old.confidence_method,
        epistemic_status=changes.get("epistemic_status", old.epistemic_status),
        origin=old.origin,
        source_id=old.source_id,
        dataset_id=old.dataset_id,
    )
    if old.recorded_at > now:
        raise ValidationFailure("correction time precedes the original record time")
    old.superseded_at = now
    db.add(new)
    db.flush()
    return new


def retract(db: Session, rel_id: str, *, now: datetime | None = None) -> Relationship:
    """Stop believing a relationship (no replacement). History remains queryable with known_at before the retraction."""
    old = db.get(Relationship, rel_id)
    if old is None:
        raise NotFoundError("relationship not found")
    if old.superseded_at is not None:
        raise ConflictError("relationship version is already superseded")
    old.superseded_at = now or utcnow()
    db.flush()
    return old
