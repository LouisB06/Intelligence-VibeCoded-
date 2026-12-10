"""Evidence gate: no claim is accepted unless it cites evidence that exists AND was gathered inside this investigation.

This is the mechanical defence against fabricated sources. Agents are deterministic and tool-driven, so the gate mostly protects
against buggy or future (LLM-backed) agents; it is tested with a deliberately dishonest tool.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.db.models import Evidence, InvestigationEvent

# Agents may never assert VERIFIED (needs analyst sign-off) or HYPOTHESIS (analyst-authored).
AGENT_EPISTEMIC = ("INFERRED", "UNKNOWN")


def log(db: Session, inv_id: str, kind: str, actor: str, payload: dict[str, Any]) -> None:
    db.add(InvestigationEvent(investigation_id=inv_id, kind=kind, actor=actor, payload=payload))
    db.flush()


def investigation_evidence_ids(db: Session, inv_id: str) -> set[str]:
    rows = db.execute(
        select(InvestigationEvent.payload).where(
            InvestigationEvent.investigation_id == inv_id, InvestigationEvent.kind == "evidence.created"
        )
    ).scalars()
    return {p["evidence_id"] for p in rows}


def check_claim(db: Session, claim: dict[str, Any], allowed: set[str]) -> str | None:
    """Return a rejection reason, or None if the claim passes."""
    if not str(claim.get("text", "")).strip():
        return "empty claim text"
    if not str(claim.get("method", "")).strip():
        return "claim has no method"
    if claim.get("epistemic") not in AGENT_EPISTEMIC:
        return f"agents may only assert {AGENT_EPISTEMIC}, got {claim.get('epistemic')!r}"
    ids = claim.get("evidence_ids") or []
    if not ids:
        return "no evidence cited"
    foreign = [i for i in ids if i not in allowed]
    if foreign:
        return f"evidence not gathered in this investigation: {foreign[:3]}"
    found = set(db.execute(select(Evidence.id).where(Evidence.id.in_(ids))).scalars())
    if found != set(ids):
        return "cited evidence does not exist"
    return None


def submit(db: Session, inv_id: str, agent: str, task_id: str, claims: list[dict[str, Any]]) -> tuple[int, int]:
    allowed = investigation_evidence_ids(db, inv_id)
    ok = bad = 0
    for c in claims:
        why = check_claim(db, c, allowed)
        if why:
            bad += 1
            log(
                db,
                inv_id,
                "claim.rejected",
                agent,
                {"task": task_id, "reason": why, "text": str(c.get("text", ""))[:300]},
            )
        else:
            ok += 1
            log(db, inv_id, "claim.accepted", agent, {"task": task_id, **c})
    return ok, bad
