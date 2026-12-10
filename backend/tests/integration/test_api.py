from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import PASSWORD

P = "/api/v1"


def test_health_live_and_ready(client: TestClient) -> None:
    assert client.get(f"{P}/health/live").json()["status"] == "alive"
    r = client.get(f"{P}/health/ready")
    body = r.json()
    assert r.status_code == 200 and body["status"] == "ready"
    by = {c["name"]: c for c in body["checks"]}
    assert by["database"]["status"] == "UP"
    # unconfigured services are reported honestly, never faked as UP
    assert all(by[n]["status"] == "NOT_CONFIGURED" for n in ("redis", "neo4j", "opensearch", "kafka"))


def test_auth_required_and_login_failure(client: TestClient) -> None:
    assert client.get(f"{P}/auth/me").status_code == 401
    r = client.post(f"{P}/auth/login", data={"username": "alice_admin", "password": "wrong"})
    assert r.status_code == 401 and r.headers["content-type"].startswith("application/problem+json")
    assert client.post(f"{P}/auth/login", data={"username": "ghost", "password": PASSWORD}).status_code == 401


def test_me_lists_permissions(client: TestClient, analyst: dict[str, str]) -> None:
    me = client.get(f"{P}/auth/me", headers=analyst).json()
    assert me["role"] == "analyst" and "ingest:run" in me["permissions"] and "ontology:write" not in me["permissions"]


def test_bad_token_rejected(client: TestClient) -> None:
    assert client.get(f"{P}/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_rbac_enforced(
    client: TestClient, viewer: dict[str, str], analyst: dict[str, str], admin: dict[str, str]
) -> None:
    assert client.get(f"{P}/ontology", headers=viewer).status_code == 200
    assert client.get(f"{P}/audit", headers=analyst).status_code == 403
    assert client.get(f"{P}/observatory/services", headers=viewer).status_code == 403
    assert client.get(f"{P}/audit", headers=admin).status_code == 200


def test_active_ontology_is_seeded(client: TestClient, viewer: dict[str, str]) -> None:
    o = client.get(f"{P}/ontology", headers=viewer).json()
    assert o["version"] == "1.0.0" and o["is_active"] and len(o["definition"]["entity_types"]) == 10


def test_validate_endpoints(client: TestClient, analyst: dict[str, str]) -> None:
    ok = client.post(
        f"{P}/ontology/validate/entity", headers=analyst, json={"entity_type": "Person", "properties": {"name": "X"}}
    ).json()
    assert ok["valid"] and ok["ontology_version"] == "1.0.0"
    bad = client.post(
        f"{P}/ontology/validate/entity", headers=analyst, json={"entity_type": "Person", "properties": {}}
    ).json()
    assert not bad["valid"] and bad["issues"][0]["code"] == "missing_property"
    rel = client.post(
        f"{P}/ontology/validate/relationship",
        headers=analyst,
        json={"rel_type": "DIRECTS", "source_type": "Location", "target_type": "Company"},
    ).json()
    assert not rel["valid"]
    # unknown request fields are rejected (extra=forbid)
    assert (
        client.post(
            f"{P}/ontology/validate/entity", headers=analyst, json={"entity_type": "Person", "properties": {}, "x": 1}
        ).status_code
        == 422
    )


def test_ontology_publish_flow_and_audit(client: TestClient, admin: dict[str, str], analyst: dict[str, str]) -> None:
    cur = client.get(f"{P}/ontology", headers=admin).json()["definition"]
    nxt = {
        **cur,
        "version": "1.1.0",
        "changelog": "add Vessel",
        "entity_types": [*cur["entity_types"], {"name": "Vessel", "properties": [{"name": "name", "required": True}]}],
    }
    assert client.post(f"{P}/ontology/versions", headers=analyst, json=nxt).status_code == 403
    r = client.post(f"{P}/ontology/versions", headers=admin, json=nxt)
    assert r.status_code == 201, r.text
    assert client.get(f"{P}/ontology", headers=admin).json()["version"] == "1.1.0"
    old = client.get(f"{P}/ontology/versions/1.0.0", headers=admin).json()
    assert not old["is_active"] and len(old["definition"]["entity_types"]) == 10  # history preserved
    # duplicate version and insufficient bump are rejected
    assert client.post(f"{P}/ontology/versions", headers=admin, json=nxt).status_code == 422
    breaking = {
        **nxt,
        "version": "1.2.0",
        "entity_types": [e for e in nxt["entity_types"] if e["name"] != "Supplier"],
        "relationship_types": [r for r in nxt["relationship_types"] if r["name"] != "SUPPLIES"],
    }
    r = client.post(f"{P}/ontology/versions", headers=admin, json=breaking)
    assert r.status_code == 422 and r.json()["errors"][0]["code"] == "insufficient_version_bump"
    audit = client.get(f"{P}/audit?action=ontology.publish", headers=admin).json()
    assert len(audit["items"]) == 1 and audit["items"][0]["actor"] == "alice_admin"
    assert client.get(f"{P}/audit/verify", headers=admin).json()["ok"] is True


def test_failed_login_is_audited(client: TestClient, admin: dict[str, str]) -> None:
    client.post(f"{P}/auth/login", data={"username": "alice_admin", "password": "bad"})
    items = client.get(f"{P}/audit?action=auth.login_failed", headers=admin).json()["items"]
    assert items and items[0]["actor"] == "alice_admin"


def test_validation_errors_are_problem_json(client: TestClient, admin: dict[str, str]) -> None:
    r = client.get(f"{P}/audit?limit=9999", headers=admin)
    assert r.status_code == 422 and r.json()["errors"][0]["path"].endswith("limit") and r.json()["request_id"]


def test_metrics_and_queues_reflect_real_activity(client: TestClient, admin: dict[str, str]) -> None:
    client.get(f"{P}/health/live")
    m = client.get(f"{P}/observatory/metrics", headers=admin).json()
    assert m["counters"]["http.status.2xx"] >= 1
    assert any(k.startswith("http.latency.GET /api/v1/health/live") for k in m["histograms"])
    q = client.get(f"{P}/observatory/queues", headers=admin).json()
    assert q["ingestion_jobs_queued"] == 0 and q["agent_tasks_failed"] == 0


def test_rate_limiting(settings, engine) -> None:  # type: ignore[no-untyped-def]
    from atlas.api.app import create_app

    s = settings.model_copy(update={"rate_limit_per_minute": 3})
    with TestClient(create_app(s, engine)) as c:
        codes = [c.get(f"{P}/ontology").status_code for _ in range(6)]
        assert codes[:3] == [401] * 3 and codes[3:] == [429] * 3
        assert c.get(f"{P}/health/live").status_code == 200  # health exempt


def test_security_headers_and_request_id(client: TestClient) -> None:
    r = client.get(f"{P}/health/live", headers={"X-Request-ID": "abc123"})
    assert r.headers["x-request-id"] == "abc123" and r.headers["x-content-type-options"] == "nosniff"
