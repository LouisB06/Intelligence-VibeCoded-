"""Deterministic investigation report. No free text is generated: the report is a structured, hash-stamped rendering of the
investigation's accepted claims, their evidence, gaps, hypotheses, tasks and approvals. Regenerating from an unchanged
investigation yields the identical content_hash (timestamps are metadata, not part of the hash)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.agents.gate import investigation_evidence_ids
from atlas.core.errors import ConflictError
from atlas.db.models import Evidence, Hypothesis, Investigation, InvestigationEvent, InvestigationTask, Report

GENERATOR = "report-1.0"


def _h(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def build(db: Session, inv: Investigation) -> tuple[dict[str, Any], str]:
    if inv.status == "DRAFT":
        raise ConflictError("run the investigation before generating a report")
    evs = (
        db.execute(
            select(InvestigationEvent)
            .where(InvestigationEvent.investigation_id == inv.id)
            .order_by(InvestigationEvent.id)
        )
        .scalars()
        .all()
    )
    claims = [e.payload | {"agent": e.actor} for e in evs if e.kind == "claim.accepted"]
    rejected = [e.payload for e in evs if e.kind == "claim.rejected"]
    ev_ids = sorted(investigation_evidence_ids(db, inv.id))
    excerpts = (
        {
            e.id: {"kind": e.kind, "excerpt": e.excerpt}
            for e in db.execute(select(Evidence).where(Evidence.id.in_(ev_ids))).scalars()
        }
        if ev_ids
        else {}
    )
    tasks = (
        db.execute(
            select(InvestigationTask).where(InvestigationTask.investigation_id == inv.id).order_by(InvestigationTask.id)
        )
        .scalars()
        .all()
    )
    summary = next((t.result["data"] for t in tasks if t.tool == "synthesis.summarise" and t.result), None)
    approvals = [
        {"task": e.payload["task"], "decision": e.kind.split(".")[1], "by": e.actor, "note": e.payload.get("note")}
        for e in evs
        if e.kind in ("task.approved", "task.rejected")
    ]
    hyps = (
        db.execute(select(Hypothesis).where(Hypothesis.investigation_id == inv.id).order_by(Hypothesis.id))
        .scalars()
        .all()
    )
    content = {
        "title": inv.title,
        "objective": inv.objective,
        "status": inv.status,
        "dataset_scope": inv.dataset_scope,
        "outcome": summary["outcome"] if summary else "NOT_SYNTHESISED",
        "claims": [
            {
                "text": c["text"],
                "epistemic": c["epistemic"],
                "method": c["method"],
                "agent": c["agent"],
                "evidence": [
                    {"id": i, **excerpts.get(i, {"kind": "?", "excerpt": "(missing)"})} for i in c["evidence_ids"]
                ],
            }
            for c in claims
        ],
        "claims_rejected_by_gate": len(rejected),
        "information_gaps": summary["information_gaps"] if summary else [],
        "hypotheses": [{"statement": h.statement, "status": h.status} for h in hyps],
        "tasks": [{"agent": t.agent, "tool": t.tool, "status": t.status, "attempts": t.attempts} for t in tasks],
        "approvals": approvals,
        "statement": "Generated deterministically from the investigation record. Agent claims are leads, none is VERIFIED; unusual does not mean wrongdoing.",
    }
    return content, _h(
        {
            "events": [(e.id, e.kind, e.payload) for e in evs],
            "evidence": ev_ids,
            "hyp": [(h.id, h.status) for h in hyps],
        }
    )


def generate(db: Session, inv: Investigation) -> Report:
    content, inputs_hash = build(db, inv)
    content_hash = _h(content)
    existing = (
        db.execute(select(Report).where(Report.investigation_id == inv.id, Report.content_hash == content_hash))
        .scalars()
        .first()
    )
    if existing:
        return existing  # identical state → same report, no duplicate
    r = Report(
        investigation_id=inv.id,
        content=content,
        content_hash=content_hash,
        inputs_hash=inputs_hash,
        generator_version=GENERATOR,
    )
    db.add(r)
    db.flush()
    return r


def markdown(r: Report) -> str:
    c = r.content
    out = [
        f"# {c['title']}",
        "",
        f"*Objective:* {c['objective']}",
        f"*Status:* {c['status']} · *Outcome:* {c['outcome']}",
        f"*Report hash:* `{r.content_hash}` (generator {r.generator_version})",
        "",
        f"> {c['statement']}",
        "",
        "## Findings",
    ]
    if not c["claims"]:
        out.append("_No claim passed the evidence gate: insufficient evidence._")
    for i, cl in enumerate(c["claims"], 1):
        out += [
            f"{i}. **[{cl['epistemic']}]** {cl['text']}  \n   _method:_ {cl['method']} · _agent:_ {cl['agent']}"
        ] + [f"   - evidence `{e['id'][:8]}` ({e['kind']}): {e['excerpt']}" for e in cl["evidence"]]
    out += [
        "",
        f"_{c['claims_rejected_by_gate']} claim(s) were rejected by the evidence gate._",
        "",
        "## Information gaps",
    ] + ([f"- {g}" for g in c["information_gaps"]] or ["- none recorded"])
    out += ["", "## Hypotheses"] + ([f"- {h['statement']} — **{h['status']}**" for h in c["hypotheses"]] or ["- none"])
    out += ["", "## Approvals"] + (
        [
            f"- task `{a['task'][:8]}`: {a['decision']} by {a['by']}" + (f" ({a['note']})" if a["note"] else "")
            for a in c["approvals"]
        ]
        or ["- none required or given"]
    )
    out += ["", "## Execution", "| agent | tool | status | attempts |", "|---|---|---|---|"] + [
        f"| {t['agent']} | {t['tool']} | {t['status']} | {t['attempts']} |" for t in c["tasks"]
    ]
    return "\n".join(out) + "\n"
