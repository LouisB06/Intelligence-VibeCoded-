from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from atlas.core.config import Settings
from atlas.db.models import AuditLog, DatasetPermission, User
from atlas.security.audit import verify_chain
from tests.conftest import login

API = "/api/v1"
CSV = b"rec,full_name,dob,email\nr1,Ann Archer,1980-02-03,ann@example.test\nr2,Bo Baker,1975-05-06,bo@example.test\nr3,,1970-01-01,x@example.test\n"
MAPPING = {
    "kind": "entity",
    "entity_type": "Person",
    "id_field": "rec",
    "fields": {"name": "full_name", "date_of_birth": "dob", "email": "email"},
}


@pytest.fixture(autouse=True)
def _data_dir(settings: Settings, tmp_path: Path) -> None:
    settings.data_dir = str(tmp_path / "data")


def _upload(
    client: TestClient, h: dict[str, str], dataset: str = "ds1", content: bytes = CSV, mapping: dict | None = None
):  # type: ignore[no-untyped-def]
    return client.post(
        f"{API}/ingest/jobs",
        headers=h,
        data={"mapping": json.dumps(mapping or MAPPING), "dataset": dataset},
        files={"file": ("people.csv", content, "text/csv")},
    )


def test_requires_auth_and_permission(client: TestClient, viewer: dict[str, str]) -> None:
    assert client.get(f"{API}/ingest/jobs").status_code == 401
    r = _upload(client, viewer)
    assert r.status_code == 403
    assert client.post(f"{API}/resolution/run", headers=viewer, json={"dataset_id": "x"}).status_code == 403


def test_detect_schema_suggests_mapping(client: TestClient, analyst: dict[str, str]) -> None:
    r = client.post(f"{API}/ingest/detect-schema", headers=analyst, files={"file": ("p.csv", CSV, "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["format"] == "csv" and body["sampled_rows"] == 3
    assert {c["column"] for c in body["columns"]} >= {"rec", "full_name", "dob", "email"}
    assert body["entity_type_suggestions"][0]["entity_type"] == "Person"


def test_upload_job_runs_and_reports_rejections(client: TestClient, analyst: dict[str, str]) -> None:
    r = _upload(client, analyst)
    assert r.status_code == 202, r.text
    jid = r.json()["id"]
    j = client.get(f"{API}/ingest/jobs/{jid}", headers=analyst).json()  # background task already ran
    assert j["status"] == "SUCCEEDED"
    assert (j["records_total"], j["records_accepted"], j["records_rejected"]) == (3, 2, 1)
    errs = client.get(f"{API}/ingest/jobs/{jid}/errors", headers=analyst).json()["items"]
    assert len(errs) == 1 and errs[0]["code"]
    ents = client.get(f"{API}/entities", headers=analyst, params={"q": "ann"}).json()
    assert ents["total"] == 1
    eid = ents["items"][0]["id"]
    assert ents["items"][0]["epistemic_status"] == "UNKNOWN"
    prov = client.get(f"{API}/entities/{eid}/provenance", headers=analyst).json()
    assert prov["records"] and prov["records"][0]["source"].startswith("upload/")


def test_upload_validation(client: TestClient, analyst: dict[str, str], settings: Settings) -> None:
    assert _upload(client, analyst, mapping={"kind": "entity"}).status_code == 422  # invalid mapping
    assert _upload(client, analyst, content=b"").status_code == 422  # empty
    settings.max_upload_mb = 1
    assert _upload(client, analyst, content=b"a,b\n" + b"1,2\n" * 400_000).status_code == 422  # > 1 MB


def test_dataset_level_isolation(client: TestClient, analyst: dict[str, str], admin: dict[str, str]) -> None:
    assert _upload(client, analyst, dataset="mine").status_code == 202
    jid = client.get(f"{API}/ingest/jobs", headers=analyst).json()["items"][0]["id"]
    # a second analyst with no permission on the dataset must not see or reach it
    with client.app.state.session_factory() as s:  # type: ignore[attr-defined]
        from atlas.security.passwords import hash_password

        s.add(User(username="carol_analyst", role="analyst", password_hash=hash_password("correct-horse-battery")))
        s.commit()
    other = login(client, "carol_analyst")
    assert client.get(f"{API}/ingest/jobs", headers=other).json()["items"] == []
    assert client.get(f"{API}/ingest/jobs/{jid}", headers=other).status_code == 404
    assert client.get(f"{API}/entities", headers=other).json()["total"] == 0
    assert client.get(f"{API}/datasets", headers=other).json()["items"] == []
    # admin sees everything
    assert len(client.get(f"{API}/ingest/jobs", headers=admin).json()["items"]) == 1
    # READ-only grant allows viewing but not writing
    with client.app.state.session_factory() as s:  # type: ignore[attr-defined]
        carol = s.execute(select(User).where(User.username == "carol_analyst")).scalar_one()
        ds_id = client.get(f"{API}/datasets", headers=admin).json()["items"][0]["id"]
        s.add(DatasetPermission(dataset_id=ds_id, user_id=carol.id, level="READ"))
        s.commit()
    assert client.get(f"{API}/ingest/jobs/{jid}", headers=other).status_code == 200
    assert client.post(f"{API}/resolution/run", headers=other, json={"dataset_id": ds_id}).status_code == 403


def test_synthetic_to_resolution_flow(client: TestClient, analyst: dict[str, str], admin: dict[str, str]) -> None:
    r = client.post(f"{API}/ingest/synthetic", headers=analyst, json={"seed": 9, "scale": 0.03})
    assert r.status_code == 202, r.text
    assert r.json()["origin"] == "SYNTHETIC"
    jobs = client.get(f"{API}/ingest/jobs", headers=analyst).json()["items"]
    assert jobs and all(j["status"] == "SUCCEEDED" for j in jobs)
    ds = client.get(f"{API}/datasets", headers=analyst).json()["items"][0]
    assert ds["origin"] == "SYNTHETIC"

    run = client.post(f"{API}/resolution/run", headers=analyst, json={"dataset_id": ds["id"]})
    assert run.status_code == 202
    rr = client.get(f"{API}/resolution/runs/{run.json()['id']}", headers=analyst).json()
    assert rr["status"] == "SUCCEEDED", rr
    assert rr["summary"]["families"]["person"]["auto_merged"] == 0

    cands = client.get(f"{API}/resolution/candidates", headers=analyst, params={"min_posterior": 0.9}).json()["items"]
    assert cands and all(c["posterior"] >= 0.9 for c in cands)
    cid = cands[0]["id"]
    detail = client.get(f"{API}/resolution/candidates/{cid}", headers=analyst).json()
    assert detail["explanation"] and detail["a"]["origin"] == "SYNTHETIC"

    # analysts may reject/defer but only reviewers/admins may confirm a merge
    assert (
        client.post(
            f"{API}/resolution/candidates/{cid}/decision", headers=analyst, json={"decision": "CONFIRM"}
        ).status_code
        == 403
    )
    ok = client.post(
        f"{API}/resolution/candidates/{cid}/decision", headers=admin, json={"decision": "CONFIRM", "note": "same"}
    )
    assert ok.status_code == 200, ok.text
    mid = ok.json()["merge_id"]
    assert mid
    assert (
        client.post(
            f"{API}/resolution/candidates/{cid}/decision", headers=admin, json={"decision": "REJECT"}
        ).status_code
        == 409
    )
    assert client.post(f"{API}/resolution/merges/{mid}/revert", headers=analyst).status_code == 403
    assert client.post(f"{API}/resolution/merges/{mid}/revert", headers=admin).status_code == 200
    assert client.post(f"{API}/resolution/merges/{mid}/revert", headers=admin).status_code == 409
    assert (
        client.post(
            f"{API}/resolution/candidates/{cands[1]['id']}/decision", headers=analyst, json={"decision": "REJECT"}
        ).status_code
        == 200
    )

    m = client.get(f"{API}/resolution/metrics", headers=analyst).json()
    assert m["basis"] == "synthetic ground truth" and any(x["metric"] == "person:precision@0.5" for x in m["metrics"])

    # decisions are audited and the hash chain still verifies
    with client.app.state.session_factory() as s:  # type: ignore[attr-defined]
        acts = {a for (a,) in s.execute(select(AuditLog.action))}
        assert {
            "resolution.confirm",
            "resolution.revert",
            "resolution.reject",
            "resolution.run",
            "ingest.synthetic.create",
        } <= acts
        assert verify_chain(s).ok


def test_entity_search_escapes_wildcards(client: TestClient, analyst: dict[str, str]) -> None:
    assert _upload(client, analyst).status_code == 202
    assert client.get(f"{API}/entities", headers=analyst, params={"q": "%"}).json()["total"] == 0
    assert client.get(f"{API}/entities/nope", headers=analyst).status_code == 404
