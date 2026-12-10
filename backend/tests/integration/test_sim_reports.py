from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.db.models import AuditLog, Dataset, DatasetPermission, Entity, Relationship, SimulationRun, User
from tests.conftest import login

API = "/api/v1"


def _scenario(client: TestClient, h: dict[str, str], **kw: Any) -> dict[str, Any]:
    r = client.post(f"{API}/sim/scenarios", headers=h, json={"name": "s1", "generate": {"seed": 3}, "seed": 11, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_scenario_run_is_reproducible_labelled_and_audited(client: TestClient, db: Session) -> None:
    h, viewer = login(client, "bob_analyst"), login(client, "vic_viewer")
    assert (
        client.post(f"{API}/sim/scenarios", headers=viewer, json={"name": "x1", "generate": {"seed": 1}}).status_code
        == 403
    )
    sc = _scenario(client, h)
    assert sc["origin"] == "SIMULATED" and "Not a prediction" in sc["banner"]
    node = sc["network"]["nodes"][0]["id"]
    sc2 = _scenario(client, h, disruptions=[{"node_id": node, "p_fail": 1.0}])
    r1 = client.post(f"{API}/sim/scenarios/{sc2['id']}/run", headers=h, json={"trials": 1000}).json()
    r2 = client.post(f"{API}/sim/scenarios/{sc2['id']}/run", headers=h, json={"trials": 1000}).json()
    assert (
        r1["results"] == r2["results"] and r1["params_hash"] == r2["params_hash"] and r1["results"]["simulated"] is True
    )
    assert r1["results"]["delivery_fraction"]["delta_mean"] <= 0
    assert client.get(f"{API}/sim/runs/{r1['id']}", headers=viewer).json()["results"]["banner"].startswith("SIMULATED")
    assert db.execute(select(SimulationRun)).scalars().first().simulated is True  # type: ignore[union-attr]
    assert "sim.run" in db.execute(select(AuditLog.action)).scalars().all()


def test_invalid_scenarios_rejected(client: TestClient) -> None:
    h = login(client, "bob_analyst")
    cyc = {"nodes": [{"id": "a"}, {"id": "b"}], "edges": [["a", "b"], ["b", "a"]]}
    assert client.post(f"{API}/sim/scenarios", headers=h, json={"name": "cyc", "network": cyc}).status_code == 422
    assert (
        client.post(
            f"{API}/sim/scenarios", headers=h, json={"name": "both", "network": cyc, "generate": {"seed": 1}}
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{API}/sim/scenarios",
            headers=h,
            json={"name": "baddis", "generate": {"seed": 1}, "disruptions": [{"node_id": "nope"}]},
        ).status_code
        == 422
    )
    sc = _scenario(client, h)
    assert client.post(f"{API}/sim/scenarios/{sc['id']}/run", headers=h, json={"trials": 5}).status_code == 422


def test_compare_flags_incomparable_networks(client: TestClient) -> None:
    h = login(client, "bob_analyst")
    a, b = (
        _scenario(client, h),
        client.post(f"{API}/sim/scenarios", headers=h, json={"name": "other", "generate": {"seed": 99}}).json(),
    )
    runs = [
        client.post(f"{API}/sim/scenarios/{s['id']}/run", headers=h, json={"trials": 200, "sensitivity": False}).json()[
            "id"
        ]
        for s in (a, a, b)
    ]
    same = client.post(f"{API}/sim/compare", headers=h, json={"run_ids": runs[:2]}).json()
    assert same["comparable"] is True and same["caveat"] is None and same["banner"].startswith("SIMULATED")
    diff = client.post(f"{API}/sim/compare", headers=h, json={"run_ids": [runs[0], runs[2]]}).json()
    assert diff["comparable"] is False and "different networks" in diff["caveat"]


# ------------------------------------------------------------------ reports
def _investigation(client: TestClient, db: Session) -> tuple[dict[str, str], str]:
    ds = Dataset(name="rep", origin="SYNTHETIC")
    db.add(ds)
    db.flush()
    ids = []
    for n in ("A", "B"):
        e = Entity(entity_type="Company", canonical_name=n, attributes={}, dataset_id=ds.id, origin="SYNTHETIC")
        db.add(e)
        db.flush()
        ids.append(e.id)
    db.add(
        Relationship(
            rel_type="OWNS", source_entity_id=ids[0], target_entity_id=ids[1], dataset_id=ds.id, origin="SYNTHETIC"
        )
    )
    bob = db.execute(select(User).where(User.username == "bob_analyst")).scalar_one()
    db.add(DatasetPermission(dataset_id=ds.id, user_id=bob.id, level="WRITE"))
    db.commit()
    h = login(client, "bob_analyst")
    inv = client.post(
        f"{API}/investigations",
        headers=h,
        json={"title": "Rep", "objective": "report me", "dataset_ids": [ds.id], "subject_entity_ids": ids},
    ).json()
    return h, inv["id"]


def test_report_requires_a_run_is_deterministic_and_cites_evidence(client: TestClient, db: Session) -> None:
    h, iid = _investigation(client, db)
    assert client.post(f"{API}/investigations/{iid}/report", headers=h).status_code == 409  # still DRAFT
    client.post(f"{API}/investigations/{iid}/start", headers=h)
    r1 = client.post(f"{API}/investigations/{iid}/report", headers=h).json()
    r2 = client.post(f"{API}/investigations/{iid}/report", headers=h).json()
    assert (
        r1["id"] == r2["id"] and r1["content_hash"] == r2["content_hash"]
    )  # unchanged state → same report, no duplicate
    c = r1["content"]
    assert (
        c["claims"]
        and all(cl["evidence"] and cl["epistemic"] in ("INFERRED", "UNKNOWN") for cl in c["claims"])
        and "none is VERIFIED" in c["statement"]
    )
    client.post(f"{API}/investigations/{iid}/hypotheses", headers=h, json={"statement": "A controls B in practice"})
    r3 = client.post(f"{API}/investigations/{iid}/report", headers=h).json()
    assert r3["content_hash"] != r1["content_hash"] and r3["inputs_hash"] != r1["inputs_hash"]  # new input → new hash
    md = client.get(f"{API}/reports/{r1['id']}?format=md", headers=h)
    assert (
        md.status_code == 200
        and r1["content_hash"] in md.text
        and "## Information gaps" in md.text
        and "evidence `" in md.text
    )


def test_report_access_follows_investigation_membership(client: TestClient, db: Session) -> None:
    h, iid = _investigation(client, db)
    client.post(f"{API}/investigations/{iid}/start", headers=h)
    rid = client.post(f"{API}/investigations/{iid}/report", headers=h).json()["id"]
    assert client.get(f"{API}/reports/{rid}", headers=login(client, "vic_viewer")).status_code == 404
    assert client.get(f"{API}/reports/{rid}", headers=login(client, "alice_admin")).status_code == 200


def test_observatory_agent_and_model_endpoints_report_real_counts(
    client: TestClient, db: Session, admin: dict[str, str]
) -> None:
    h, iid = _investigation(client, db)
    client.post(f"{API}/investigations/{iid}/start", headers=h)
    a = client.get(f"{API}/observatory/agents", headers=admin).json()
    assert (
        a["tool_calls"] >= 6
        and a["claims_accepted"] >= 1
        and a["tasks_by_status"]["SUCCEEDED"] >= 6
        and a["gate_rejection_rate"] == 0.0
    )
    assert client.get(f"{API}/observatory/agents", headers=h).status_code == 403  # system:read is admin-only
    m = client.get(f"{API}/observatory/models", headers=admin).json()
    assert m["items"] == [] and "synthetic" in m["basis"].lower()
