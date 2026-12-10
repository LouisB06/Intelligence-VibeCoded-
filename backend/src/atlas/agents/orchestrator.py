"""DAG orchestrator: dependency-ordered execution, retries, tool-permission enforcement, approval checkpoints, append-only event log."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.agents import gate
from atlas.agents.gate import log
from atlas.agents.tools import CONSEQUENTIAL, REGISTRY, Ctx, ToolError, ToolPermissionError
from atlas.core.errors import ConflictError, NotFoundError
from atlas.db.models import Evidence, Investigation, InvestigationTask
from atlas.security.audit import write_audit
from atlas.security.rbac import has_permission

SOFT = {
    "synthesiser",
    "verifier",
}  # run once dependencies are terminal, even if some failed (failures become reported gaps)
TERMINAL = {"SUCCEEDED", "FAILED", "SKIPPED"}


def plan(db: Session, inv: Investigation, subjects: list[str], escalate: bool) -> None:
    """Default investigation DAG for 1–5 subject entities."""
    tasks: list[InvestigationTask] = []

    def add(
        agent: str,
        tool: str,
        params: dict[str, Any],
        deps: list[InvestigationTask] | None = None,
        approval: bool = False,
    ) -> InvestigationTask:
        t = InvestigationTask(
            investigation_id=inv.id,
            agent=agent,
            tool=tool,
            params=params,
            depends_on=[d.id for d in deps or []],
            requires_approval=approval,
        )
        db.add(t)
        db.flush()
        tasks.append(t)
        return t

    for s in subjects:
        add("graph_explorer", "graph.neighbourhood", {"entity_id": s, "depth": 2})
        add("reasoner", "reasoning.belief", {"entity_id": s})
    if len(subjects) >= 2:
        add("graph_explorer", "graph.paths", {"a": subjects[0], "b": subjects[1]})
    an = add("anomaly_analyst", "discovery.anomalies", {"entity_ids": subjects})
    add("entity_resolver", "resolution.candidates", {"entity_ids": subjects})
    if escalate:
        add("escalation_officer", "anomaly.escalate", {"from_task": an.id}, [an], approval=True)
    pre = list(tasks)
    v = add("verifier", "verify.hypotheses", {}, pre)
    add("synthesiser", "synthesis.summarise", {}, [*pre, v])


def _ready(t: InvestigationTask, by_id: dict[str, InvestigationTask]) -> bool:
    deps = [by_id[d] for d in t.depends_on]
    return all(d.status in TERMINAL for d in deps) if t.agent in SOFT else all(d.status == "SUCCEEDED" for d in deps)


def _execute(db: Session, inv: Investigation, t: InvestigationTask, ctx: Ctx, user_role: str) -> None:
    tool = REGISTRY.get(t.tool)
    if tool is None:
        raise ToolError(f"unknown tool {t.tool!r}")
    if t.agent not in tool.agents:
        raise ToolPermissionError(f"agent {t.agent!r} is not allowed to call {t.tool!r}")
    if not has_permission(user_role, tool.permission):
        raise ToolPermissionError(f"user role {user_role!r} lacks {tool.permission!r} required by {t.tool!r}")
    out = tool.fn(ctx, t.params)
    ids = []
    for e in out.get("evidence", []):
        ev = Evidence(kind=e["kind"], excerpt=e["excerpt"], created_by=f"agent:{t.agent}")
        db.add(ev)
        db.flush()
        ids.append(ev.id)
        log(db, inv.id, "evidence.created", t.agent, {"evidence_id": ev.id, "task": t.id, "kind": e["kind"]})
    claims = [
        {
            **{k: v for k, v in c.items() if k != "evidence"},
            "evidence_ids": [ids[i] for i in c.get("evidence", []) if 0 <= i < len(ids)],
        }
        for c in out.get("claims", [])
    ]
    ok, bad = gate.submit(db, inv.id, t.agent, t.id, claims)
    if out.get("gaps"):
        log(db, inv.id, "task.gaps", t.agent, {"task": t.id, "gaps": out["gaps"]})
    t.result = {
        "summary": out.get("summary"),
        "data": out.get("data", {}),
        "evidence_ids": ids,
        "claims_accepted": ok,
        "claims_rejected": bad,
    }
    ctx.results[t.id] = t.result


def run(
    db: Session, inv: Investigation, user_id: str, user_name: str, user_role: str, allowed_datasets: set[str] | None
) -> None:
    scope = frozenset(inv.dataset_scope if allowed_datasets is None else set(inv.dataset_scope) & allowed_datasets)
    ctx = Ctx(db, inv.id, user_id, scope)
    inv.status = "RUNNING"
    log(db, inv.id, "run.started", user_name, {"scope": sorted(scope)})
    tasks = list(
        db.execute(
            select(InvestigationTask).where(InvestigationTask.investigation_id == inv.id).order_by(InvestigationTask.id)
        ).scalars()
    )
    by_id = {t.id: t for t in tasks}
    for t in tasks:
        if t.status == "SUCCEEDED" and t.result:
            ctx.results[t.id] = t.result
    progressed = True
    while progressed:
        progressed = False
        for t in tasks:
            if t.status in TERMINAL or t.status == "AWAITING_APPROVAL" and not t.approved_by:
                continue
            deps = [by_id[d] for d in t.depends_on]
            if t.agent not in SOFT and any(d.status in ("FAILED", "SKIPPED") for d in deps):
                t.status = "SKIPPED"
                log(
                    db,
                    inv.id,
                    "task.skipped",
                    t.agent,
                    {"task": t.id, "tool": t.tool, "reason": "a dependency did not succeed"},
                )
                progressed = True
                continue
            if not _ready(t, by_id):
                continue
            tool = REGISTRY.get(t.tool)
            if (
                tool and t.agent in tool.agents and tool.side_effect == CONSEQUENTIAL and not t.approved_by
            ):  # capability is checked before asking a human
                t.status = "AWAITING_APPROVAL"
                log(db, inv.id, "task.awaiting_approval", t.agent, {"task": t.id, "tool": t.tool})
                continue
            progressed = True
            t.status = "RUNNING"
            while True:
                t.attempts += 1
                log(db, inv.id, "tool.call", t.agent, {"task": t.id, "tool": t.tool, "attempt": t.attempts})
                try:
                    with db.begin_nested():
                        _execute(db, inv, t, ctx, user_role)
                    t.status = "SUCCEEDED"
                    log(db, inv.id, "task.succeeded", t.agent, {"task": t.id, "tool": t.tool})
                    break
                except ToolError as e:  # permanent
                    t.status, t.error = "FAILED", str(e)
                    if isinstance(e, ToolPermissionError):
                        write_audit(
                            db,
                            action="agent.tool_denied",
                            actor_id=user_id,
                            actor_name=user_name,
                            target_type="investigation_task",
                            target_id=t.id,
                            detail={"agent": t.agent, "tool": t.tool, "reason": str(e)},
                        )
                    log(
                        db,
                        inv.id,
                        "tool.denied" if isinstance(e, ToolPermissionError) else "task.failed",
                        t.agent,
                        {"task": t.id, "tool": t.tool, "error": str(e)},
                    )
                    break
                except NotFoundError as e:
                    t.status, t.error = "FAILED", str(e)
                    log(db, inv.id, "task.failed", t.agent, {"task": t.id, "tool": t.tool, "error": str(e)})
                    break
                except Exception as e:  # noqa: BLE001 - transient: retry up to max_attempts
                    t.error = f"{type(e).__name__}: {e}"
                    if t.attempts >= t.max_attempts:
                        t.status = "FAILED"
                        log(db, inv.id, "task.failed", t.agent, {"task": t.id, "tool": t.tool, "error": t.error})
                        break
                    log(db, inv.id, "task.retry", t.agent, {"task": t.id, "error": t.error})
    states = {t.status for t in tasks}
    inv.status = (
        "AWAITING_APPROVAL" if "AWAITING_APPROVAL" in states else "FAILED" if "FAILED" in states else "COMPLETED"
    )
    log(db, inv.id, "run.finished", user_name, {"status": inv.status})


def decide(
    db: Session, inv: Investigation, task_id: str, approve: bool, user_id: str, user_name: str, note: str | None
) -> InvestigationTask:
    t = db.get(InvestigationTask, task_id)
    if t is None or t.investigation_id != inv.id:
        raise NotFoundError("task not found")
    if t.status != "AWAITING_APPROVAL":
        raise ConflictError("task is not awaiting approval")
    if user_id == inv.created_by:
        raise ConflictError("the investigation's creator cannot approve its consequential actions (two-person rule)")
    if approve:
        t.approved_by = user_id
    else:
        t.status = "SKIPPED"
    log(
        db,
        inv.id,
        "task.approved" if approve else "task.rejected",
        user_name,
        {"task": t.id, "tool": t.tool, "note": note},
    )
    write_audit(
        db,
        action="agent.approve" if approve else "agent.reject",
        actor_id=user_id,
        actor_name=user_name,
        target_type="investigation_task",
        target_id=t.id,
        detail={"tool": t.tool, "note": note},
    )
    return t
