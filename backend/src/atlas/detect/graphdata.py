"""In-memory snapshot of the *current* graph (merged duplicates collapsed to their root) for analytics."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.db.models import Entity, Relationship


@dataclass
class Edge:
    id: str
    type: str
    src: str
    dst: str
    props: dict[str, Any]
    valid_from: datetime | None


@dataclass
class GraphData:
    dataset_ids: frozenset[str]
    entities: dict[str, tuple[str, str, dict[str, Any]]] = field(
        default_factory=dict
    )  # root id -> (type, name, attributes)
    edges: list[Edge] = field(default_factory=list)
    out: dict[str, list[Edge]] = field(default_factory=lambda: defaultdict(list))
    inn: dict[str, list[Edge]] = field(default_factory=lambda: defaultdict(list))
    merged_to: dict[str, str] = field(default_factory=dict)  # every entity id -> root id

    def root(self, eid: str) -> str:
        return self.merged_to.get(eid, eid)

    def name(self, eid: str) -> str:
        e = self.entities.get(eid)
        return e[1] if e else eid

    def type(self, eid: str) -> str:
        e = self.entities.get(eid)
        return e[0] if e else "?"


def load(db: Session, dataset_ids: frozenset[str]) -> GraphData:
    gd = GraphData(dataset_ids)
    parent: dict[str, str] = {}
    rows = db.execute(
        select(Entity.id, Entity.entity_type, Entity.canonical_name, Entity.attributes, Entity.merged_into_id).where(
            Entity.dataset_id.in_(dataset_ids)
        )
    )
    raw = {i: (t, n, a, m) for i, t, n, a, m in rows}
    for i, (_, _, _, m) in raw.items():
        if m:
            parent[i] = m

    def find(x: str) -> str:
        seen = set()
        while x in parent and x not in seen:
            seen.add(x)
            x = parent[x]
        return x

    for i, (t, n, a, _) in raw.items():
        rt = find(i)
        gd.merged_to[i] = rt
        if rt == i:
            gd.entities[i] = (t, n, a or {})
    q = select(Relationship).where(Relationship.superseded_at.is_(None), Relationship.dataset_id.in_(dataset_ids))
    for r in db.execute(q).scalars():
        s, d = gd.root(r.source_entity_id), gd.root(r.target_entity_id)
        if s == d or s not in gd.entities or d not in gd.entities:
            continue
        e = Edge(r.id, r.rel_type, s, d, r.properties or {}, r.valid_from)
        gd.edges.append(e)
        gd.out[s].append(e)
        gd.inn[d].append(e)
    return gd
