"""Permissioned tool registry. Every tool declares the permission the *user* needs, a side-effect class, and which agents may call it.

A tool returns {"summary", "evidence": [{kind, excerpt}], "claims": [{text, evidence: [index into evidence], method, epistemic}], "gaps": [str], "data": {}}.
The orchestrator materialises evidence rows and sends claims through the evidence gate.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.db.models import Anomaly, Entity, ERCandidate, Hypothesis, HypothesisEvidence, Relationship
from atlas.graph import service as g
from atlas.reasoning import service as reasoning

READ, WRITE_INTERNAL, CONSEQUENTIAL = "READ", "WRITE_INTERNAL", "CONSEQUENTIAL"


class ToolError(Exception):
    """Non-retryable: the request itself is wrong (bad params, out of scope)."""


class ToolPermissionError(ToolError):
    pass


@dataclass
class Ctx:
    db: Session
    inv_id: str
    user_id: str
    datasets: frozenset[str]
    results: dict[str, dict[str, Any]] = field(default_factory=dict)  # task id -> result (for from_task params)

    def entity(self, eid: str) -> Entity:
        e = g.root_of(self.db, eid)
        if e.dataset_id not in self.datasets:
            raise ToolError("entity is outside this investigation's dataset scope")
        return e


@dataclass
class Tool:
    name: str
    side_effect: str
    permission: str
    agents: frozenset[str]
    fn: Callable[[Ctx, dict[str, Any]], dict[str, Any]]


REGISTRY: dict[str, Tool] = {}


def tool(
    name: str, side_effect: str, permission: str, agents: set[str]
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        REGISTRY[name] = Tool(name, side_effect, permission, frozenset(agents), fn)
        return fn

    return deco


AGENTS = (
    "graph_explorer",
    "anomaly_analyst",
    "entity_resolver",
    "reasoner",
    "verifier",
    "escalation_officer",
    "synthesiser",
)


def _view(ctx: Ctx) -> g.View:
    return g.View(datasets=ctx.datasets)


@tool("graph.neighbourhood", READ, "entity:read", {"graph_explorer"})
def neighbourhood(ctx: Ctx, p: dict[str, Any]) -> dict[str, Any]:
    e = ctx.entity(p["entity_id"])
    depth = min(int(p.get("depth", 2)), 3)
    sg = g.neighbourhood(ctx.db, e.id, depth, _view(ctx))
    direct = [x for x in sg.edges.values() if e.id in (x["source"], x["target"])]
    types: dict[str, int] = {}
    for x in direct:
        types[x["type"]] = types.get(x["type"], 0) + 1
    ev = [
        {
            "kind": "OBSERVATION",
            "excerpt": f"graph neighbourhood of {e.canonical_name} ({e.id}), depth {depth}: {len(sg.nodes) - 1} entities, "
            f"{len(sg.edges)} relationships; direct relationship ids: {[x['id'] for x in direct][:10]}",
        }
    ]
    claims = [
        {
            "text": f"{e.canonical_name} has {len(direct)} direct relationships in scope ({', '.join(f'{k}×{v}' for k, v in sorted(types.items())) or 'none'}) "
            f"and {len(sg.nodes) - 1} entities within {depth} hops. This is what the data records, not independently verified.",
            "evidence": [0],
            "method": "graph.neighbourhood (current-belief view)",
            "epistemic": "UNKNOWN",
        }
    ]
    if not direct:
        claims = []  # nothing substantive to claim; reported as a gap
    gaps = ["neighbourhood was truncated at the size limit; counts are lower bounds"] if sg.truncated else []
    if not direct:
        gaps.append(f"{e.canonical_name} has no recorded relationships in scope")
    return {
        "summary": f"{len(sg.nodes)} nodes",
        "evidence": ev,
        "claims": claims,
        "gaps": gaps,
        "data": {"direct": len(direct)},
    }


@tool("graph.paths", READ, "entity:read", {"graph_explorer"})
def paths(ctx: Ctx, p: dict[str, Any]) -> dict[str, Any]:
    a, b = ctx.entity(p["a"]), ctx.entity(p["b"])
    r = g.shortest_path(ctx.db, a.id, b.id, _view(ctx))
    if r["found"]:
        route = " → ".join(n["name"] for n in r["nodes"])
        ev = [
            {
                "kind": "OBSERVATION",
                "excerpt": f"shortest path ({r['length']} hops): {route}; relationship ids {[x['id'] for x in r['edges']]}",
            }
        ]
        return {
            "summary": route,
            "evidence": ev,
            "gaps": [],
            "data": {"found": True},
            "claims": [
                {
                    "text": f"A {r['length']}-hop path connects {a.canonical_name} and {b.canonical_name}: {route}. A connection is not evidence of wrongdoing.",
                    "evidence": [0],
                    "method": "graph.paths (BFS, current-belief view)",
                    "epistemic": "UNKNOWN",
                }
            ],
        }
    return {
        "summary": "no path",
        "evidence": [],
        "claims": [],
        "data": {"found": False},
        "gaps": [
            f"no path found between {a.canonical_name} and {b.canonical_name} within the search limit — absence of a recorded path is not proof they are unconnected"
        ],
    }


@tool("discovery.anomalies", READ, "entity:read", {"anomaly_analyst"})
def anomalies(ctx: Ctx, p: dict[str, Any]) -> dict[str, Any]:
    subj = {ctx.entity(i).id for i in p["entity_ids"]}
    hits = [a for a in ctx.db.execute(select(Anomaly)).scalars() if subj & set(a.entities)]
    ev, claims = [], []
    for a in hits:
        ev.append(
            {
                "kind": "DERIVATION",
                "excerpt": f"anomaly {a.id}: method={a.method} severity={a.severity} status={a.status}; {a.explanation[:300]}",
            }
        )
        claims.append(
            {
                "text": f"Flagged by {a.method} ({a.severity}): {a.explanation} Unusual does not mean wrongdoing.",
                "evidence": [len(ev) - 1],
                "method": f"discovery.{a.method}",
                "epistemic": "INFERRED",
            }
        )
    gaps = (
        []
        if hits
        else ["no stored anomalies touch the subject entities (detection may not have been run on this dataset)"]
    )
    return {
        "summary": f"{len(hits)} anomalies",
        "evidence": ev,
        "claims": claims,
        "gaps": gaps,
        "data": {"anomaly_ids": [a.id for a in hits]},
    }


@tool("resolution.candidates", READ, "entity:read", {"entity_resolver"})
def er_candidates(ctx: Ctx, p: dict[str, Any]) -> dict[str, Any]:
    subj = {ctx.entity(i).id for i in p["entity_ids"]}
    rows = (
        ctx.db.execute(
            select(ERCandidate).where(
                ERCandidate.status == "PENDING",
                (ERCandidate.entity_a_id.in_(subj)) | (ERCandidate.entity_b_id.in_(subj)),
            )
        )
        .scalars()
        .all()
    )
    ev, claims = [], []
    for c in rows:
        other = c.entity_b_id if c.entity_a_id in subj else c.entity_a_id
        oe = ctx.db.get(Entity, other)
        if oe is None or oe.dataset_id not in ctx.datasets:
            continue
        ev.append(
            {
                "kind": "DERIVATION",
                "excerpt": f"ER candidate {c.id}: posterior {c.posterior:.3f} (model {c.model_version}), status PENDING",
            }
        )
        claims.append(
            {
                "text": f"Possible duplicate record: {oe.canonical_name} (match probability {c.posterior:.2f} under the Fellegi–Sunter model, unreviewed).",
                "evidence": [len(ev) - 1],
                "method": "resolution.fellegi_sunter",
                "epistemic": "INFERRED",
            }
        )
    return {
        "summary": f"{len(ev)} candidates",
        "evidence": ev,
        "claims": claims,
        "gaps": [] if ev else ["no pending duplicate candidates for the subjects"],
        "data": {},
    }


@tool("reasoning.belief", READ, "entity:read", {"reasoner"})
def belief(ctx: Ctx, p: dict[str, Any]) -> dict[str, Any]:
    e = ctx.entity(p["entity_id"])
    rels = (
        ctx.db.execute(
            select(Relationship)
            .where(
                Relationship.superseded_at.is_(None),
                Relationship.dataset_id.in_(ctx.datasets),
                (Relationship.source_entity_id == e.id) | (Relationship.target_entity_id == e.id),
            )
            .limit(int(p.get("limit", 5)))
        )
        .scalars()
        .all()
    )
    ev, claims = [], []
    for r in rels:
        b = reasoning.belief(ctx.db, r.id)
        ev.append(
            {
                "kind": "DERIVATION",
                "excerpt": f"belief for relationship {r.id} ({r.rel_type}): {b['independent_sources']} independent source(s), "
                f"{b['weight_of_evidence_bits']} bits, p={b['probability_under_assumptions']}",
            }
        )
        claims.append(
            {
                "text": f"{r.rel_type} link: probability {b['probability_under_assumptions']:.2f} under stated assumptions "
                f"({b['independent_sources']} independent source(s); prior 0.5 assumed, reliabilities near default until analysts assess).",
                "evidence": [len(ev) - 1],
                "method": "reasoning.belief (log-odds)",
                "epistemic": "INFERRED",
            }
        )
    return {
        "summary": f"{len(ev)} beliefs",
        "evidence": ev,
        "claims": claims,
        "gaps": [] if ev else ["no current relationships to assess"],
        "data": {},
    }


def hypothesis_status(db: Session, h: Hypothesis) -> str:
    rows = db.execute(select(HypothesisEvidence).where(HypothesisEvidence.hypothesis_id == h.id)).scalars().all()
    sup, ref = sum(r.supports for r in rows), sum(not r.supports for r in rows)
    if sup and ref:
        return "OPEN"  # conflicting evidence: leave to the analyst
    return "SUPPORTED" if sup else "REFUTED" if ref else "INSUFFICIENT_EVIDENCE"


@tool("verify.hypotheses", WRITE_INTERNAL, "investigation:write", {"verifier"})
def verify(ctx: Ctx, p: dict[str, Any]) -> dict[str, Any]:
    hs = ctx.db.execute(select(Hypothesis).where(Hypothesis.investigation_id == ctx.inv_id)).scalars().all()
    out = {}
    for h in hs:
        h.status = hypothesis_status(ctx.db, h)
        out[h.id] = h.status
    return {
        "summary": f"{len(hs)} hypotheses checked",
        "evidence": [],
        "claims": [],
        "gaps": [],
        "data": {"statuses": out},
    }


@tool("anomaly.escalate", CONSEQUENTIAL, "anomaly:review", {"escalation_officer"})
def escalate(ctx: Ctx, p: dict[str, Any]) -> dict[str, Any]:
    ids = ctx.results.get(p["from_task"], {}).get("data", {}).get("anomaly_ids", [])
    n = 0
    for a in ctx.db.execute(select(Anomaly).where(Anomaly.id.in_(ids))).scalars():
        if a.status != "ESCALATED":
            a.status, a.reviewed_by, a.note = (
                "ESCALATED",
                ctx.user_id,
                f"escalated by investigation {ctx.inv_id} after human approval",
            )
            n += 1
    return {"summary": f"{n} anomalies escalated", "evidence": [], "claims": [], "gaps": [], "data": {"escalated": n}}


@tool("synthesis.summarise", READ, "entity:read", {"synthesiser"})
def summarise(ctx: Ctx, p: dict[str, Any]) -> dict[str, Any]:
    from atlas.db.models import InvestigationEvent

    evs = (
        ctx.db.execute(
            select(InvestigationEvent)
            .where(InvestigationEvent.investigation_id == ctx.inv_id)
            .order_by(InvestigationEvent.id)
        )
        .scalars()
        .all()
    )
    accepted = [e.payload for e in evs if e.kind == "claim.accepted"]
    rejected = sum(e.kind == "claim.rejected" for e in evs)
    gaps = [x for e in evs if e.kind == "task.gaps" for x in e.payload["gaps"]]
    failed = [e.payload for e in evs if e.kind in ("task.failed", "tool.denied")]
    outcome = "FINDINGS" if accepted else "INSUFFICIENT_EVIDENCE"
    gaps += [f"task {f['task']} ({f['tool']}) failed: {f['error']}" for f in failed]
    return {
        "summary": outcome,
        "evidence": [],
        "claims": [],
        "gaps": [],
        "data": {
            "outcome": outcome,
            "accepted_claims": len(accepted),
            "rejected_claims": rejected,
            "information_gaps": gaps,
            "statement": "Agent findings are leads from deterministic tools over the ingested data. None is VERIFIED; verification needs analyst sign-off.",
        },
    }
