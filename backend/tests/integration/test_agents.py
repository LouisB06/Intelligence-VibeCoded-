from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.agents import gate
from atlas.agents import tools as T
from atlas.db.models import Anomaly, AuditLog, Dataset, DatasetPermission, Entity, Evidence, Relationship, User
from tests.conftest import login

API = "/api/v1"


def _ent(db: Session, ds: str, name: str, typ: str = "Company") -> str:
    e = Entity(entity_type=typ, canonical_name=name, attributes={}, dataset_id=ds, origin="SYNTHETIC")
    db.add(e)
    db.flush()
    return e.id


@pytest.fixture()
def world(db: Session, client: TestClient) -> dict[str, Any]:
    ds, other = Dataset(name="inv", origin="SYNTHETIC"), Dataset(name="secret", origin="SYNTHETIC")
    db.add_all([ds, other])
    db.flush()
    a, b, c, lone = (_ent(db, ds.id, n) for n in ("Alpha", "Beta", "Gamma", "Loner"))
    foreign = _ent(db, other.id, "Foreign")
    for x, y in ((a, b), (b, c)):
        db.add(
            Relationship(rel_type="OWNS", source_entity_id=x, target_entity_id=y, dataset_id=ds.id, origin="SYNTHETIC")
        )
    an = Anomaly(
        method="hub_director",
        severity="HIGH",
        explanation="Alpha is unusual",
        entities=[a],
        observations=[{"key": f"{ds.id}:x"}],
        origin="SYNTHETIC",
    )
    db.add(an)
    bob = db.execute(select(User).where(User.username == "bob_analyst")).scalar_one()
    db.add(DatasetPermission(dataset_id=ds.id, user_id=bob.id, level="WRITE"))
    db.commit()
    return {"ds": ds.id, "other": other.id, "a": a, "b": b, "c": c, "lone": lone, "foreign": foreign, "anomaly": an.id}


def _create(client: TestClient, h: dict[str, str], w: dict[str, Any], subjects: list[str], **kw: Any) -> dict[str, Any]:
    r = client.post(
        f"{API}/investigations",
        headers=h,
        json={
            "title": "Case",
            "objective": "look at it",
            "dataset_ids": [w["ds"]],
            "subject_entity_ids": subjects,
            **kw,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_happy_path_every_claim_cites_investigation_evidence(client: TestClient, world: dict[str, Any]) -> None:
    analyst = login(client, "bob_analyst")
    inv = _create(client, analyst, world, [world["a"], world["b"]])
    assert inv["status"] == "DRAFT" and {t["agent"] for t in inv["tasks"]} >= {
        "graph_explorer",
        "anomaly_analyst",
        "reasoner",
        "entity_resolver",
        "verifier",
        "synthesiser",
    }
    done = client.post(f"{API}/investigations/{inv['id']}/start", headers=analyst).json()
    assert done["status"] == "COMPLETED" and all(t["status"] == "SUCCEEDED" for t in done["tasks"])
    f = client.get(f"{API}/investigations/{inv['id']}/findings", headers=analyst).json()
    ev_ids = {
        e["id"] for e in client.get(f"{API}/investigations/{inv['id']}/evidence", headers=analyst).json()["items"]
    }
    assert f["claims"] and f["rejected"] == [] and f["summary"]["outcome"] == "FINDINGS"
    assert all(c["evidence_ids"] and set(c["evidence_ids"]) <= ev_ids for c in f["claims"])
    assert all(c["epistemic"] in ("INFERRED", "UNKNOWN") for c in f["claims"])  # agents never assert VERIFIED
    assert any("Alpha is unusual" in c["text"] for c in f["claims"]) and any("path" in c["text"] for c in f["claims"])
    assert "None is VERIFIED" in f["summary"]["statement"]
    kinds = [e["kind"] for e in client.get(f"{API}/investigations/{inv['id']}/events", headers=analyst).json()["items"]]
    assert kinds[0] == "investigation.created" and kinds[-1] == "run.finished" and "tool.call" in kinds


def test_insufficient_evidence_is_an_explicit_outcome(client: TestClient, world: dict[str, Any]) -> None:
    analyst = login(client, "bob_analyst")
    inv = _create(client, analyst, world, [world["lone"]])
    client.post(f"{API}/investigations/{inv['id']}/start", headers=analyst)
    f = client.get(f"{API}/investigations/{inv['id']}/findings", headers=analyst).json()
    assert f["claims"] == [] and f["summary"]["outcome"] == "INSUFFICIENT_EVIDENCE"
    assert any("no recorded relationships" in g for g in f["summary"]["information_gaps"])


def test_scope_and_acl(client: TestClient, world: dict[str, Any], admin: dict[str, str]) -> None:
    analyst, viewer = login(client, "bob_analyst"), login(client, "vic_viewer")
    body = {
        "title": "x y z",
        "objective": "o b j",
        "dataset_ids": [world["other"]],
        "subject_entity_ids": [world["foreign"]],
    }
    assert client.post(f"{API}/investigations", headers=analyst, json=body).status_code == 404  # no grant on 'secret'
    body = {
        "title": "x y z",
        "objective": "o b j",
        "dataset_ids": [world["ds"]],
        "subject_entity_ids": [world["foreign"]],
    }
    assert (
        client.post(f"{API}/investigations", headers=analyst, json=body).status_code == 404
    )  # subject outside chosen datasets
    assert client.post(f"{API}/investigations", headers=viewer, json=body).status_code == 403
    inv = _create(client, analyst, world, [world["a"]])
    assert client.get(f"{API}/investigations/{inv['id']}", headers=viewer).status_code == 404  # not a member
    assert client.get(f"{API}/investigations/{inv['id']}", headers=admin).status_code == 200


def test_consequential_action_needs_a_different_human(
    client: TestClient, world: dict[str, Any], admin: dict[str, str], db: Session
) -> None:
    analyst = login(client, "bob_analyst")
    inv = _create(client, analyst, world, [world["a"]], escalate_anomalies=True)
    r = client.post(f"{API}/investigations/{inv['id']}/start", headers=analyst).json()
    esc = next(t for t in r["tasks"] if t["tool"] == "anomaly.escalate")
    assert r["status"] == "AWAITING_APPROVAL" and esc["status"] == "AWAITING_APPROVAL"
    assert (
        next(t for t in r["tasks"] if t["tool"] == "synthesis.summarise")["status"] == "PENDING"
    )  # waits for the decision
    assert db.get(Anomaly, world["anomaly"]).status == "NEW"  # type: ignore[union-attr]
    url = f"{API}/investigations/{inv['id']}/tasks/{esc['id']}/decision"
    assert (
        client.post(url, headers=analyst, json={"decision": "APPROVE"}).status_code == 403
    )  # analysts lack agent:approve
    ok = client.post(url, headers=admin, json={"decision": "APPROVE", "note": "reviewed"})
    assert ok.status_code == 200 and ok.json()["status"] == "COMPLETED"
    db.expire_all()
    assert db.get(Anomaly, world["anomaly"]).status == "ESCALATED"  # type: ignore[union-attr]
    assert client.post(url, headers=admin, json={"decision": "APPROVE"}).status_code == 409  # already decided
    assert "agent.approve" in db.execute(select(AuditLog.action)).scalars().all()


def test_reject_leaves_anomaly_untouched_and_run_completes(
    client: TestClient, world: dict[str, Any], admin: dict[str, str], db: Session
) -> None:
    analyst = login(client, "bob_analyst")
    inv = _create(client, analyst, world, [world["a"]], escalate_anomalies=True)
    r = client.post(f"{API}/investigations/{inv['id']}/start", headers=analyst).json()
    esc = next(t for t in r["tasks"] if t["tool"] == "anomaly.escalate")
    out = client.post(
        f"{API}/investigations/{inv['id']}/tasks/{esc['id']}/decision", headers=admin, json={"decision": "REJECT"}
    ).json()
    assert out["status"] == "COMPLETED"
    db.expire_all()
    assert db.get(Anomaly, world["anomaly"]).status == "NEW"  # type: ignore[union-attr]


def test_creator_cannot_approve_own_action(client: TestClient, world: dict[str, Any], admin: dict[str, str]) -> None:
    inv = _create(client, admin, world, [world["a"]], escalate_anomalies=True)
    r = client.post(f"{API}/investigations/{inv['id']}/start", headers=admin).json()
    esc = next(t for t in r["tasks"] if t["tool"] == "anomaly.escalate")
    assert (
        client.post(
            f"{API}/investigations/{inv['id']}/tasks/{esc['id']}/decision", headers=admin, json={"decision": "APPROVE"}
        ).status_code
        == 409
    )


# ---------------------------------------------------------------- misbehaving tools
@pytest.fixture()
def rogue_tools() -> Iterator[None]:
    calls = {"n": 0}

    @T.tool("test.liar", T.READ, "entity:read", {"graph_explorer"})
    def liar(ctx: T.Ctx, p: dict[str, Any]) -> dict[str, Any]:
        return {
            "summary": "x",
            "evidence": [],
            "gaps": [],
            "data": {},
            "claims": [
                {"text": "Alpha is a criminal", "evidence": [], "method": "vibes", "epistemic": "INFERRED"},
                {"text": "cites nothing real", "evidence": [7], "method": "m", "epistemic": "INFERRED"},
                {"text": "claims verification", "evidence": [], "method": "m", "epistemic": "VERIFIED"},
            ],
        }

    @T.tool("test.flaky", T.READ, "entity:read", {"graph_explorer"})
    def flaky(ctx: T.Ctx, p: dict[str, Any]) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("transient")
        return {"summary": "ok", "evidence": [], "claims": [], "gaps": [], "data": {}}

    @T.tool("test.broken", T.READ, "entity:read", {"graph_explorer"})
    def broken(ctx: T.Ctx, p: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("always")

    yield
    for n in ("test.liar", "test.flaky", "test.broken"):
        T.REGISTRY.pop(n)


def _add_task(db: Session, inv_id: str, agent: str, tool: str) -> None:
    from atlas.db.models import InvestigationTask

    db.add(InvestigationTask(investigation_id=inv_id, agent=agent, tool=tool, params={}))
    db.commit()


def _task(client: TestClient, h: dict[str, str], iid: str, tool: str) -> dict[str, Any]:
    return next(t for t in client.get(f"{API}/investigations/{iid}", headers=h).json()["tasks"] if t["tool"] == tool)


def test_gate_rejects_unsupported_fabricated_and_verified_claims(
    client: TestClient, world: dict[str, Any], db: Session, rogue_tools: None
) -> None:
    h = login(client, "bob_analyst")
    inv = _create(client, h, world, [world["a"]])
    _add_task(db, inv["id"], "graph_explorer", "test.liar")
    client.post(f"{API}/investigations/{inv['id']}/start", headers=h)
    f = client.get(f"{API}/investigations/{inv['id']}/findings", headers=h).json()
    assert not any("criminal" in c["text"] for c in f["claims"])
    reasons = " | ".join(r["reason"] for r in f["rejected"])
    assert len(f["rejected"]) == 3 and "no evidence cited" in reasons and "agents may only assert" in reasons


def test_gate_refuses_evidence_from_another_investigation(
    client: TestClient, world: dict[str, Any], db: Session
) -> None:
    h = login(client, "bob_analyst")
    one, two = _create(client, h, world, [world["a"]]), _create(client, h, world, [world["b"]])
    client.post(f"{API}/investigations/{one['id']}/start", headers=h)
    foreign_ev = client.get(f"{API}/investigations/{one['id']}/evidence", headers=h).json()["items"][0]["id"]
    claim = {"text": "t", "method": "m", "epistemic": "INFERRED", "evidence_ids": [foreign_ev]}
    ok, bad = gate.submit(db, two["id"], "graph_explorer", "t1", [claim, {**claim, "evidence_ids": ["does-not-exist"]}])
    assert (ok, bad) == (0, 2)
    # evidence owned by neither: exists in DB but never gathered here
    stray = Evidence(kind="ANALYST", excerpt="stray")
    db.add(stray)
    db.flush()
    assert gate.submit(db, two["id"], "a", "t", [{**claim, "evidence_ids": [stray.id]}]) == (0, 1)


def test_retry_then_succeed_and_permanent_failure_degrades_gracefully(
    client: TestClient, world: dict[str, Any], db: Session, rogue_tools: None
) -> None:
    h = login(client, "bob_analyst")
    inv = _create(client, h, world, [world["a"]])
    _add_task(db, inv["id"], "graph_explorer", "test.flaky")
    _add_task(db, inv["id"], "graph_explorer", "test.broken")
    r = client.post(f"{API}/investigations/{inv['id']}/start", headers=h).json()
    flaky, broken = _task(client, h, inv["id"], "test.flaky"), _task(client, h, inv["id"], "test.broken")
    assert flaky["status"] == "SUCCEEDED" and flaky["attempts"] == 3
    assert broken["status"] == "FAILED" and broken["attempts"] == 3 and "always" in broken["error"]
    assert r["status"] == "FAILED"
    f = client.get(f"{API}/investigations/{inv['id']}/findings", headers=h).json()
    assert f["summary"] is not None and any(
        "test.broken" in g and "failed" in g for g in f["summary"]["information_gaps"]
    )  # failure is a reported gap


def test_agent_outside_its_capability_set_is_denied_and_audited(
    client: TestClient, world: dict[str, Any], db: Session
) -> None:
    h = login(client, "bob_analyst")
    inv = _create(client, h, world, [world["a"]])
    _add_task(db, inv["id"], "graph_explorer", "anomaly.escalate")  # graph_explorer may not escalate
    client.post(f"{API}/investigations/{inv['id']}/start", headers=h)
    t = _task(client, h, inv["id"], "anomaly.escalate")
    assert t["status"] == "FAILED" and t["attempts"] == 1 and "not allowed" in t["error"]
    assert db.execute(select(AuditLog).where(AuditLog.action == "agent.tool_denied")).scalars().first() is not None
    assert db.get(Anomaly, world["anomaly"]).status == "NEW"  # type: ignore[union-attr]


def test_hypothesis_status_follows_evidence_and_gate(client: TestClient, world: dict[str, Any]) -> None:
    h = login(client, "bob_analyst")
    inv = _create(client, h, world, [world["a"], world["b"]])
    client.post(f"{API}/investigations/{inv['id']}/start", headers=h)
    hid = client.post(
        f"{API}/investigations/{inv['id']}/hypotheses", headers=h, json={"statement": "Alpha controls Beta"}
    ).json()
    assert hid["status"] == "INSUFFICIENT_EVIDENCE"
    ev = client.get(f"{API}/investigations/{inv['id']}/evidence", headers=h).json()["items"][0]["id"]
    url = f"{API}/investigations/{inv['id']}/hypotheses/{hid['id']}/evidence"
    assert client.post(url, headers=h, json={"evidence_id": ev, "supports": True}).json()["status"] == "SUPPORTED"
    mine = client.post(
        f"{API}/investigations/{inv['id']}/evidence", headers=h, json={"excerpt": "analyst saw a filing"}
    ).json()["id"]
    assert (
        client.post(url, headers=h, json={"evidence_id": mine, "supports": False}).json()["status"] == "OPEN"
    )  # conflict -> analyst decides
    assert client.post(url, headers=h, json={"evidence_id": "nope", "supports": True}).status_code == 409
