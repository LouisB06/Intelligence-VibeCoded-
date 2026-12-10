from __future__ import annotations

import math
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.core.errors import ConflictError
from atlas.db.models import Anomaly, AuditLog, Dataset, DataSource, Entity, Relationship
from atlas.detect import detectors as d
from atlas.detect.graphdata import load
from atlas.detect.runner import run_detection
from atlas.reasoning import service as reasoning
from tests.conftest import login

API = "/api/v1"


# ------------------------------------------------------------------ pure maths
def test_modified_z_flags_outlier_and_handles_ties() -> None:
    med, mad, zs = d.modified_z([1, 2, 2, 3, 2, 2, 50])
    assert med == 2 and mad > 0 and zs[-1] > d.Z_THRESHOLD and max(abs(z) for z in zs[:-1]) < 3.5
    _, _, flat = d.modified_z([5, 5, 5, 5])
    assert flat == [0.0] * 4
    _, spread, tied = d.modified_z([1, 1, 1, 1, 1, 1, 9])  # MAD = 0 -> meanAD fallback
    assert spread > 0 and tied[-1] > d.Z_THRESHOLD


def test_scc_finds_cycles_not_chains() -> None:
    adj = {"a": ["b"], "b": ["c"], "c": ["a", "d"], "d": ["e"], "e": []}
    comps = [sorted(c) for c in d._sccs(set(adj), adj) if len(c) > 1]
    assert comps == [["a", "b", "c"]]
    deep = {str(i): [str(i + 1)] for i in range(5000)} | {"5000": ["0"]}  # iterative: no recursion limit
    assert [len(c) for c in d._sccs(set(deep), deep) if len(c) > 1] == [5001]


# ------------------------------------------------------------------ detectors on a hand-built graph
def _ent(db: Session, ds: str, typ: str, name: str, **attrs: object) -> str:
    e = Entity(entity_type=typ, canonical_name=name, attributes=dict(attrs), dataset_id=ds, origin="SYNTHETIC")
    db.add(e)
    db.flush()
    return e.id


def _rel(db: Session, ds: str, typ: str, a: str, b: str, vf: datetime | None = None, **props: object) -> None:
    db.add(
        Relationship(
            rel_type=typ,
            source_entity_id=a,
            target_entity_id=b,
            valid_from=vf,
            properties=dict(props),
            dataset_id=ds,
            origin="SYNTHETIC",
        )
    )


@pytest.fixture()
def world(db: Session) -> dict[str, str]:
    ds = Dataset(name="det", origin="SYNTHETIC")
    db.add(ds)
    db.flush()
    w = {"ds": ds.id}
    # ownership cycle X->Y->Z->X, two members at the same address; plus a harmless chain
    x, y, z = (_ent(db, ds.id, "Company", n, address="1 Shell St" if n != "Z" else "9 Other Rd") for n in "XYZ")
    w["X"] = x
    for a, b in ((x, y), (y, z), (z, x)):
        _rel(db, ds.id, "OWNS", a, b)
    c1, c2, c3 = (_ent(db, ds.id, "Company", f"Chain{i}") for i in range(3))
    _rel(db, ds.id, "OWNS", c1, c2)
    _rel(db, ds.id, "OWNS", c2, c3)
    # 15 directors with 1-2 directorships, one with 12
    orgs = [_ent(db, ds.id, "Company", f"Org{i}") for i in range(20)]
    for i in range(15):
        p = _ent(db, ds.id, "Person", f"Dir{i}")
        for o in orgs[: 1 + i % 2]:
            _rel(db, ds.id, "DIRECTS", p, o)
    hub = _ent(db, ds.id, "Person", "Hub Harry")
    w["hub"] = hub
    for o in orgs[:12]:
        _rel(db, ds.id, "DIRECTS", hub, o)
    # 15 suppliers with 1-2 buyers, one with 10
    for i in range(15):
        s = _ent(db, ds.id, "Company", f"Sup{i}")
        for o in orgs[: 1 + i % 2]:
            _rel(db, ds.id, "SUPPLIES", s, o)
    big = _ent(db, ds.id, "Company", "Mega Supplier")
    w["big"] = big
    for o in orgs[:10]:
        _rel(db, ds.id, "SUPPLIES", big, o)
    # round trip A->B->C->A with similar amounts via Transaction entities
    parties = [_ent(db, ds.id, "Company", f"Rt{i}") for i in range(3)]
    w["rt"] = parties[0]
    for i, amt in enumerate((100000.0, 101000.0, 99000.0)):
        t = _ent(db, ds.id, "Transaction", f"T{i}", amount=amt, currency="GBP")
        _rel(db, ds.id, "ASSOCIATED_WITH", parties[i], t, role="payer")
        _rel(db, ds.id, "ASSOCIATED_WITH", parties[(i + 1) % 3], t, role="payee")
    db.commit()
    return w


def test_ownership_cycle_detector(db: Session, world: dict[str, str]) -> None:
    fs = d.ownership_cycles(load(db, frozenset({world["ds"]})))
    assert len(fs) == 1 and fs[0].severity == "HIGH" and world["X"] in fs[0].entities and len(fs[0].entities) == 3
    assert "not a conclusion" in fs[0].explanation


def test_hub_and_concentration_detectors(db: Session, world: dict[str, str]) -> None:
    g = load(db, frozenset({world["ds"]}))
    hubs = d.hub_directors(g)
    assert [f.entities[0] for f in hubs] == [world["hub"]] and hubs[0].observations[0]["directs"] == 12
    conc = d.supplier_concentration(g)
    assert [f.entities[0] for f in conc] == [world["big"]]


def test_round_trip_detector(db: Session, world: dict[str, str]) -> None:
    fs = d.transaction_round_trips(load(db, frozenset({world["ds"]})))
    assert len(fs) == 1 and world["rt"] in fs[0].entities


def test_burst_detector(db: Session) -> None:
    ds = Dataset(name="b", origin="SYNTHETIC")
    db.add(ds)
    db.flush()
    ev = _ent(db, ds.id, "Event", "Ev")
    people = [_ent(db, ds.id, "Person", f"P{i}") for i in range(12)]
    for i, p in enumerate(people):
        _rel(db, ds.id, "PARTICIPATED_IN", p, ev, datetime(2020, 1 + i % 12, 1, tzinfo=UTC))
    burster = _ent(db, ds.id, "Person", "Burster")
    for k in range(14):
        _rel(
            db,
            ds.id,
            "PARTICIPATED_IN",
            burster,
            _ent(db, ds.id, "Event", f"E{k}"),
            datetime(2021, 3, 1 + k, tzinfo=UTC),
        )
    db.commit()
    fs = d.relationship_bursts(load(db, frozenset({ds.id})))
    assert len(fs) == 1 and fs[0].entities == [burster] and fs[0].observations[0]["count"] == 14


# ------------------------------------------------------------------ runner
def test_runner_persists_without_confidence_and_is_rerun_safe(db: Session, world: dict[str, str]) -> None:
    out = run_detection(db, world["ds"], ["ownership_cycle", "hub_director"])
    db.commit()
    rows = db.execute(select(Anomaly)).scalars().all()
    assert out["created"] == len(rows) == 2
    assert all(a.confidence is None and a.status == "NEW" and a.origin == "SYNTHETIC" for a in rows)
    cyc = next(a for a in rows if a.method == "ownership_cycle")
    cyc.status = "DISMISSED"
    db.commit()
    again = run_detection(db, world["ds"], ["ownership_cycle", "hub_director"])
    db.commit()
    rows = db.execute(select(Anomaly)).scalars().all()
    assert again["created"] == 1  # hub re-created; the dismissed cycle is neither deleted nor duplicated
    assert sorted(a.method for a in rows) == ["hub_director", "ownership_cycle"]
    assert next(a for a in rows if a.method == "ownership_cycle").status == "DISMISSED"


# ------------------------------------------------------------------ reasoning
def _source(db: Session, name: str, a: float = 1.0, b: float = 1.0) -> DataSource:
    s = DataSource(name=name, kind="CSV", reliability_alpha=a, reliability_beta=b)
    db.add(s)
    db.flush()
    return s


def test_reliability_posterior_and_interval(db: Session) -> None:
    s = _source(db, "s1", 9, 3)
    r = reasoning.reliability(s)
    assert r["mean"] == 0.75 and r["interval_95"][0] < 0.75 < r["interval_95"][1]
    assert reasoning.reliability(_source(db, "flat"))["mean"] == 0.5


def test_belief_combines_independent_sources_in_bits(db: Session) -> None:
    ds = Dataset(name="r", origin="SYNTHETIC")
    db.add(ds)
    db.flush()
    a, b = _ent(db, ds.id, "Person", "A"), _ent(db, ds.id, "Company", "B")
    s1, s2, s3 = _source(db, "s1", 8, 2), _source(db, "s2", 3, 1), _source(db, "s3")
    rels = []
    for s in (s1, s2, s3, s1):  # s1 asserts twice: counted once
        r = Relationship(
            rel_type="DIRECTS",
            source_entity_id=a,
            target_entity_id=b,
            source_id=s.id,
            dataset_id=ds.id,
            origin="SYNTHETIC",
        )
        db.add(r)
        rels.append(r)
    db.flush()
    out = reasoning.belief(db, rels[0].id)
    expect = math.log2(0.8 / 0.2) + math.log2(0.75 / 0.25) + 0.0
    assert out["independent_sources"] == 3 and out["weight_of_evidence_bits"] == pytest.approx(expect, abs=1e-3)
    assert out["probability_under_assumptions"] == pytest.approx(1 / (1 + 2**-expect), abs=1e-3)
    assert any("independent" in x for x in out["assumptions"])


def test_assess_updates_beta_once_per_analyst_and_audits(db: Session) -> None:
    from atlas.db.models import User

    u = User(username="u1", role="analyst", password_hash="x")
    db.add(u)
    ds = Dataset(name="r2", origin="SYNTHETIC")
    db.add(ds)
    db.flush()
    a, b = _ent(db, ds.id, "Person", "A"), _ent(db, ds.id, "Company", "B")
    s = _source(db, "sx")
    r = Relationship(
        rel_type="DIRECTS", source_entity_id=a, target_entity_id=b, source_id=s.id, dataset_id=ds.id, origin="SYNTHETIC"
    )
    db.add(r)
    db.flush()
    out = reasoning.assess(db, r.id, "INCORRECT", u.id, u.username)
    assert out["beta"] == 2.0 and out["alpha"] == 1.0
    with pytest.raises(ConflictError):
        reasoning.assess(db, r.id, "CORRECT", u.id, u.username)
    with pytest.raises(ConflictError):
        reasoning.assess(db, r.id, "MAYBE", u.id, u.username)
    assert (
        db.execute(select(AuditLog).where(AuditLog.action == "reasoning.assess")).scalars().one().detail["verdict"]
        == "INCORRECT"
    )


# ------------------------------------------------------------------ API
def test_api_run_list_action_permissions(
    client: TestClient, admin: dict[str, str], db: Session, world: dict[str, str]
) -> None:
    viewer = login(client, "vic_viewer")
    analyst = login(client, "bob_analyst")
    assert client.post(f"{API}/discovery/run", json={"dataset_id": world["ds"]}, headers=viewer).status_code == 403
    assert client.post(
        f"{API}/discovery/run", json={"dataset_id": world["ds"], "methods": ["nope"]}, headers=admin
    ).status_code in (400, 422)
    r = client.post(f"{API}/discovery/run", json={"dataset_id": world["ds"]}, headers=admin)
    assert r.status_code == 200 and r.json()["created"] >= 4
    lst = client.get(f"{API}/anomalies", headers=admin).json()
    assert lst["total"] >= 4 and lst["items"][0]["confidence"] is None
    sev = [x["severity"] for x in lst["items"]]
    order = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
    assert [order[s] for s in sev] == sorted((order[s] for s in sev), reverse=True)
    # viewer has no dataset grant -> sees none; analyst likewise
    assert client.get(f"{API}/anomalies", headers=viewer).json()["total"] == 0
    aid = lst["items"][0]["id"]
    assert client.post(f"{API}/anomalies/{aid}/action", json={"action": "DISMISS"}, headers=viewer).status_code == 403
    assert client.post(f"{API}/anomalies/{aid}/action", json={"action": "DISMISS"}, headers=analyst).status_code in (
        403,
        404,
    )
    ok = client.post(f"{API}/anomalies/{aid}/action", json={"action": "ESCALATE", "note": "check"}, headers=admin)
    assert ok.status_code == 200 and ok.json()["status"] == "ESCALATED"
    assert client.get(f"{API}/anomalies", params={"status": "ESCALATED"}, headers=admin).json()["total"] == 1
    acts = db.execute(select(AuditLog.action)).scalars().all()
    assert "discovery.run" in acts and "anomaly.escalate" in acts


def test_api_reasoning_endpoints(client: TestClient, admin: dict[str, str], db: Session) -> None:
    ds = Dataset(name="rr", origin="SYNTHETIC")
    db.add(ds)
    db.flush()
    a, b = _ent(db, ds.id, "Person", "A"), _ent(db, ds.id, "Company", "B")
    s = _source(db, "api-src")
    r = Relationship(
        rel_type="DIRECTS", source_entity_id=a, target_entity_id=b, source_id=s.id, dataset_id=ds.id, origin="SYNTHETIC"
    )
    db.add(r)
    db.commit()
    assert any(x["name"] == "api-src" for x in client.get(f"{API}/reasoning/sources", headers=admin).json()["items"])
    assert client.get(f"{API}/reasoning/relationships/{r.id}/belief", headers=admin).json()["independent_sources"] == 1
    p = client.post(f"{API}/reasoning/relationships/{r.id}/assess", json={"verdict": "CORRECT"}, headers=admin)
    assert p.status_code == 200 and p.json()["alpha"] == 2.0
    assert (
        client.post(
            f"{API}/reasoning/relationships/{r.id}/assess", json={"verdict": "CORRECT"}, headers=admin
        ).status_code
        == 409
    )
