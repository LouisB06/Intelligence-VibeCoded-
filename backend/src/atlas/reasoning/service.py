"""Probabilistic reasoning about how far to trust sources and claims.

Source reliability: Beta(alpha, beta) over "probability an assertion from this source is correct". The prior is the column default;
it is updated ONLY by explicit analyst assessments (CORRECT -> alpha+1, INCORRECT -> beta+1), one per (analyst, relationship).
Until feedback accumulates the posterior is just the prior — the interval says so.

Claim belief: for one logical relationship (type, source, target) asserted by several *distinct* sources, each source s contributes
likelihood ratio r_s/(1-r_s) (r_s = posterior mean reliability). Weight of evidence W = sum log2(LR_s) bits; with prior odds 1:1,
P = 1/(1+2^-W). Assumptions (stated, not hidden): sources are independent (copying between sources inflates W), the prior is 0.5
(an assumption, not an estimate), and reliability is the same for every claim a source makes.
"""

from __future__ import annotations

import math
from typing import Any

from scipy.stats import beta as beta_dist
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.core.errors import ConflictError, NotFoundError
from atlas.db.models import AuditLog, DataSource, Entity, Relationship
from atlas.security.audit import write_audit


def _root(db: Session, eid: str) -> str:
    seen = set()
    while eid not in seen:
        seen.add(eid)
        e = db.get(Entity, eid)
        if e is None or not e.merged_into_id:
            return eid
        eid = e.merged_into_id
    return eid


def reliability(src: DataSource) -> dict[str, Any]:
    a, b = float(src.reliability_alpha), float(src.reliability_beta)
    lo, hi = beta_dist.interval(0.95, a, b)
    return {
        "source_id": src.id,
        "name": src.name,
        "kind": src.kind,
        "alpha": a,
        "beta": b,
        "mean": round(a / (a + b), 4),
        "interval_95": [round(float(lo), 4), round(float(hi), 4)],
        "effective_n": round(a + b, 2),
    }


def assess(
    db: Session, rel_id: str, verdict: str, user_id: str, username: str, request_id: str | None = None
) -> dict[str, Any]:
    if verdict not in ("CORRECT", "INCORRECT"):
        raise ConflictError("verdict must be CORRECT or INCORRECT")
    rel = db.get(Relationship, rel_id)
    if rel is None:
        raise NotFoundError("relationship not found")
    if rel.source_id is None:
        raise ConflictError("relationship has no source to attribute the assessment to")
    prior = db.execute(
        select(AuditLog.id).where(
            AuditLog.action == "reasoning.assess", AuditLog.target_id == rel_id, AuditLog.actor_id == user_id
        )
    ).first()
    if prior:
        raise ConflictError("you have already assessed this relationship")
    src = db.get(DataSource, rel.source_id)
    assert src is not None
    if verdict == "CORRECT":
        src.reliability_alpha += 1
    else:
        src.reliability_beta += 1
    write_audit(
        db,
        action="reasoning.assess",
        actor_id=user_id,
        actor_name=username,
        target_type="relationship",
        target_id=rel_id,
        detail={"verdict": verdict, "source": src.name},
        request_id=request_id,
    )
    db.flush()
    return reliability(src)


def belief(db: Session, rel_id: str) -> dict[str, Any]:
    rel = db.get(Relationship, rel_id)
    if rel is None:
        raise NotFoundError("relationship not found")
    s, t = _root(db, rel.source_entity_id), _root(db, rel.target_entity_id)
    same = [
        r
        for r in db.execute(
            select(Relationship)
            .where(Relationship.rel_type == rel.rel_type, Relationship.superseded_at.is_(None))
            .where(
                Relationship.source_entity_id.in_(_members(db, s)), Relationship.target_entity_id.in_(_members(db, t))
            )
        ).scalars()
    ]
    by_source: dict[str, Relationship] = {}
    for r in same:
        if r.source_id and r.source_id not in by_source:
            by_source[r.source_id] = r
    contribs, w = [], 0.0
    for sid in by_source:
        src = db.get(DataSource, sid)
        assert src is not None
        rel_info = reliability(src)
        m = min(max(rel_info["mean"], 1e-4), 1 - 1e-4)
        bits = math.log2(m / (1 - m))
        w += bits
        contribs.append(rel_info | {"weight_bits": round(bits, 3)})
    p = 1 / (1 + 2.0 ** -max(-60.0, min(60.0, w)))
    return {
        "relationship_id": rel_id,
        "type": rel.rel_type,
        "independent_sources": len(contribs),
        "weight_of_evidence_bits": round(w, 3),
        "probability_under_assumptions": round(p, 4),
        "sources": contribs,
        "assumptions": [
            "sources are independent (copying between sources would inflate this)",
            "prior probability of the claim = 0.5 (assumed, not estimated)",
            "source reliability is uniform across the claims it makes",
            "reliability priors are defaults until analysts assess claims",
        ],
    }


def _members(db: Session, root: str) -> set[str]:
    out, frontier = {root}, {root}
    while frontier:
        rows = db.execute(select(Entity.id).where(Entity.merged_into_id.in_(frontier))).scalars().all()
        frontier = {r for r in rows if r not in out}
        out |= frontier
    return out
