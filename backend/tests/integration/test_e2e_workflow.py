"""End-to-end through the public API only: synthetic ingest → resolution → graph → detection → investigation → approval → report → simulation."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import login

API = "/api/v1"


def test_full_analyst_workflow(client: TestClient, admin: dict[str, str]) -> None:
    analyst = login(client, "bob_analyst")
    assert client.post(f"{API}/ingest/synthetic", headers=analyst, json={"seed": 42, "scale": 0.05}).status_code == 202
    ds = client.get(f"{API}/datasets", headers=analyst).json()["items"][0]
    assert ds["origin"] == "SYNTHETIC"
    assert client.post(f"{API}/resolution/run", headers=analyst, json={"dataset_id": ds["id"]}).status_code == 202

    # detection finds planted anomalies and is scoped to the dataset
    run = client.post(f"{API}/discovery/run", headers=analyst, json={"dataset_id": ds["id"]}).json()
    assert run["created"] > 0 and "evaluation_vs_planted_synthetic" in run
    anomalies = client.get(f"{API}/anomalies", headers=analyst, params={"min_severity": "HIGH"}).json()["items"]
    assert anomalies and all(a["confidence"] is None for a in anomalies)  # never an invented probability

    # graph: neighbourhood of an anomalous entity under the current view
    ent = anomalies[0]["entities"][0]["id"]
    sub = client.get(f"{API}/graph/neighbourhood", headers=analyst, params={"entity_id": ent, "depth": 1}).json()
    assert ent in {n["id"] for n in sub["nodes"]}

    # investigate it; the consequential step waits for a human who is not the creator
    inv = client.post(
        f"{API}/investigations",
        headers=analyst,
        json={
            "title": "E2E",
            "objective": "check anomaly",
            "dataset_ids": [ds["id"]],
            "subject_entity_ids": [ent],
            "escalate_anomalies": True,
        },
    ).json()
    started = client.post(f"{API}/investigations/{inv['id']}/start", headers=analyst).json()
    assert started["status"] == "AWAITING_APPROVAL"
    esc = next(t for t in started["tasks"] if t["tool"] == "anomaly.escalate")
    done = client.post(
        f"{API}/investigations/{inv['id']}/tasks/{esc['id']}/decision", headers=admin, json={"decision": "APPROVE"}
    ).json()
    assert done["status"] == "COMPLETED"
    f = client.get(f"{API}/investigations/{inv['id']}/findings", headers=analyst).json()
    assert f["claims"] and all(c["evidence_ids"] for c in f["claims"]) and f["rejected"] == []
    assert client.get(f"{API}/anomalies", headers=analyst, params={"status": "ESCALATED"}).json()["total"] >= 1

    # report is stable and cites evidence
    r1 = client.post(f"{API}/investigations/{inv['id']}/report", headers=analyst).json()
    r2 = client.post(f"{API}/investigations/{inv['id']}/report", headers=analyst).json()
    assert (
        r1["content_hash"] == r2["content_hash"]
        and "Approvals" in client.get(f"{API}/reports/{r1['id']}?format=md", headers=analyst).text
    )

    # simulation is independent of the real graph and always labelled
    sc = client.post(f"{API}/sim/scenarios", headers=analyst, json={"name": "e2e", "generate": {"seed": 1}}).json()
    res = client.post(
        f"{API}/sim/scenarios/{sc['id']}/run", headers=analyst, json={"trials": 300, "sensitivity": False}
    ).json()["results"]
    assert res["simulated"] is True

    # the audit chain stayed intact through every consequential step
    assert client.get(f"{API}/audit/verify", headers=admin).json()["ok"] is True
