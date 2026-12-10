from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.core.errors import ConflictError, NotFoundError
from atlas.db.models import Dataset, Entity, Relationship, User
from atlas.graph import service as g
from atlas.security.passwords import hash_password
from tests.conftest import PASSWORD, login

API = "/api/v1"


def T(y: int, m: int = 1, d: int = 1) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


@pytest.fixture()
def world(db: Session) -> dict[str, str]:
    ds = Dataset(name="d", origin="SYNTHETIC")
    db.add(ds)
    db.flush()
    ids = {}
    for n in "ABCDEF":
        e = Entity(entity_type="Company", canonical_name=f"Co {n}", attributes={}, dataset_id=ds.id, origin="SYNTHETIC")
        db.add(e)
        db.flush()
        ids[n] = e.id
    ids["ds"] = ds.id

    def rel(
        a: str,
        b: str,
        vf: datetime | None,
        vt: datetime | None,
        rec: datetime,
        sup: datetime | None = None,
        typ: str = "OWNS",
    ) -> Relationship:
        r = Relationship(
            rel_type=typ,
            source_entity_id=ids[a],
            target_entity_id=ids[b],
            valid_from=vf,
            valid_to=vt,
            recorded_at=rec,
            superseded_at=sup,
            dataset_id=ds.id,
            origin="SYNTHETIC",
        )
        db.add(r)
        db.flush()
        return r

    rel("A", "B", T(2010), T(2015), T(2020))  # owned 2010–2015, recorded 2020
    rel("B", "C", T(2012), None, T(2020))  # open-ended
    rel("C", "D", None, None, T(2021), sup=T(2023))  # believed 2021–2023, then retracted
    rel("A", "E", T(2018), None, T(2022), typ="SUPPLIES")
    db.commit()
    return ids


def names(sg: g.Subgraph) -> set[str]:
    return {n["name"][-1] for n in sg.nodes.values()}


def test_valid_time_filter(db: Session, world: dict[str, str]) -> None:
    now = g.View()
    assert names(g.neighbourhood(db, world["A"], 1, now)) == {"A", "B", "E"}  # no valid filter: every current edge
    assert names(g.neighbourhood(db, world["A"], 1, g.View(valid_at=T(2012)))) == {"A", "B"}  # E-link starts 2018
    assert names(g.neighbourhood(db, world["A"], 1, g.View(valid_at=T(2016)))) == {"A"}  # A→B ended 2015


def test_transaction_time_filter(db: Session, world: dict[str, str]) -> None:
    # C→D was believed from 2021 to 2023 (then superseded/retracted)
    assert "D" not in names(g.neighbourhood(db, world["C"], 1, g.View()))  # now: not believed
    assert "D" in names(g.neighbourhood(db, world["C"], 1, g.View(known_at=T(2022))))  # then: believed
    assert "D" not in names(g.neighbourhood(db, world["C"], 1, g.View(known_at=T(2020, 6))))  # before it was recorded
    # A→B recorded in 2020: unknown to ATLAS in 2019 even though valid since 2010
    assert names(g.neighbourhood(db, world["A"], 1, g.View(known_at=T(2019)))) == {"A"}


def test_depth_and_limits(db: Session, world: dict[str, str]) -> None:
    assert names(g.neighbourhood(db, world["A"], 2, g.View())) == {"A", "B", "C", "E"}
    assert names(g.neighbourhood(db, world["A"], 0, g.View())) == {"A"}
    with pytest.raises(Exception, match="depth"):
        g.neighbourhood(db, world["A"], 9, g.View())
    sg = g.neighbourhood(db, world["A"], 2, g.View(), max_nodes=2)
    assert sg.truncated and len(sg.nodes) == 2


def test_rel_type_filter(db: Session, world: dict[str, str]) -> None:
    assert names(g.neighbourhood(db, world["A"], 2, g.View(rel_types=frozenset({"SUPPLIES"})))) == {"A", "E"}


def test_shortest_path(db: Session, world: dict[str, str]) -> None:
    p = g.shortest_path(db, world["A"], world["C"], g.View())
    assert p["found"] and p["length"] == 2 and [n["name"][-1] for n in p["nodes"]] == ["A", "B", "C"]
    assert not g.shortest_path(db, world["A"], world["F"], g.View())["found"]  # F isolated
    assert not g.shortest_path(db, world["A"], world["C"], g.View(valid_at=T(2016)))["found"]  # A→B ended before 2016
    assert g.shortest_path(db, world["A"], world["A"], g.View())["length"] == 0


def test_supersede_keeps_history_and_is_bitemporal(db: Session, world: dict[str, str]) -> None:
    old = db.execute(
        select(Relationship).where(
            Relationship.source_entity_id == world["A"], Relationship.target_entity_id == world["B"]
        )
    ).scalar_one()
    new = g.supersede(db, old.id, changes={"valid_to": T(2014)}, user_id="u", now=T(2024))
    db.commit()
    assert new.supersedes_id == old.id and old.superseded_at == T(2024)
    # today's belief: ownership ended 2014
    assert names(g.neighbourhood(db, world["A"], 1, g.View(valid_at=T(2014, 6)))) == {"A"}
    # what we believed in 2023: ended 2015
    assert names(g.neighbourhood(db, world["A"], 1, g.View(valid_at=T(2014, 6), known_at=T(2023)))) == {"A", "B"}
    versions = [v for v in g.timeline(db, world["A"], None) if v["type"] == "OWNS"]
    assert len(versions) == 2 and sum(v["current"] for v in versions) == 1
    with pytest.raises(ConflictError):
        g.supersede(db, old.id, changes={}, user_id="u")  # cannot correct a superseded version
    with pytest.raises(Exception, match="cannot change"):
        g.supersede(db, new.id, changes={"source_entity_id": "x"}, user_id="u")


def test_retract(db: Session, world: dict[str, str]) -> None:
    r = db.execute(select(Relationship).where(Relationship.rel_type == "SUPPLIES")).scalar_one()
    g.retract(db, r.id, now=T(2025))
    assert "E" not in names(g.neighbourhood(db, world["A"], 1, g.View()))
    assert "E" in names(g.neighbourhood(db, world["A"], 1, g.View(known_at=T(2024))))


def test_diff_on_both_axes(db: Session, world: dict[str, str]) -> None:
    d = g.diff(db, world["A"], 1, g.View(valid_at=T(2012)), g.View(valid_at=T(2019)))
    assert {n["name"][-1] for n in d["added_nodes"]} == {"E"} and {n["name"][-1] for n in d["removed_nodes"]} == {"B"}
    d2 = g.diff(db, world["C"], 1, g.View(known_at=T(2020, 6)), g.View(known_at=T(2022)))
    assert {n["name"][-1] for n in d2["added_nodes"]} == {"D"}


def test_merged_entities_collapse_to_root(db: Session, world: dict[str, str]) -> None:
    f = db.get(Entity, world["F"])
    assert f is not None
    f.merged_into_id = world["A"]  # F is a duplicate of A
    db.add(
        Relationship(
            rel_type="OWNS",
            source_entity_id=world["F"],
            target_entity_id=world["D"],
            dataset_id=world["ds"],
            origin="SYNTHETIC",
        )
    )
    db.commit()
    sg = g.neighbourhood(db, world["F"], 1, g.View())  # start from the duplicate: resolves to A's node
    assert names(sg) == {"A", "B", "E", "D"} and world["F"] not in sg.nodes
    assert g.shortest_path(db, world["F"], world["C"], g.View())["length"] == 2


def test_dataset_filter_hides_other_datasets(db: Session, world: dict[str, str]) -> None:
    other = Dataset(name="x", origin="SYNTHETIC")
    db.add(other)
    db.flush()
    with pytest.raises(NotFoundError):
        g.neighbourhood(db, world["A"], 1, g.View(datasets=frozenset({other.id})))


# ------------------------------------------------------------------ API
def test_api_flow_and_permissions(
    client: TestClient, analyst: dict[str, str], viewer: dict[str, str], admin: dict[str, str]
) -> None:
    sf = client.app.state.session_factory  # type: ignore[attr-defined]
    with sf() as s:
        ds = Dataset(name="g", origin="SYNTHETIC")
        s.add(ds)
        s.flush()
        a = Entity(entity_type="Company", canonical_name="Alpha", attributes={}, dataset_id=ds.id, origin="SYNTHETIC")
        b = Entity(
            entity_type="Location",
            canonical_name="Port",
            attributes={"latitude": 51.5, "longitude": -0.1, "country": "GB"},
            dataset_id=ds.id,
            origin="SYNTHETIC",
        )
        bad = Entity(
            entity_type="Location",
            canonical_name="Nowhere",
            attributes={"latitude": 999, "longitude": 0},
            dataset_id=ds.id,
            origin="SYNTHETIC",
        )
        s.add_all([a, b, bad])
        s.flush()
        r = Relationship(
            rel_type="LOCATED_AT",
            source_entity_id=a.id,
            target_entity_id=b.id,
            valid_from=T(2000),
            dataset_id=ds.id,
            origin="SYNTHETIC",
        )
        s.add(r)
        s.commit()
        aid, rid = a.id, r.id
        s.add(User(username="dan", role="analyst", password_hash=hash_password(PASSWORD)))
        s.commit()
        from atlas.db.models import DatasetPermission

        vic = s.execute(select(User).where(User.username == "vic_viewer")).scalar_one()
        s.add(DatasetPermission(dataset_id=ds.id, user_id=vic.id, level="READ"))
        s.commit()
    assert client.get(f"{API}/graph/neighbourhood", params={"entity_id": aid}).status_code == 401
    out = client.get(f"{API}/graph/neighbourhood", headers=viewer, params={"entity_id": aid, "depth": 1}).json()
    assert len(out["nodes"]) == 2 and len(out["edges"]) == 1
    # valid_at before the relationship began -> not visible
    out = client.get(
        f"{API}/graph/neighbourhood", headers=viewer, params={"entity_id": aid, "valid_at": "1990-01-01T00:00:00Z"}
    ).json()
    assert len(out["edges"]) == 0
    # map: only valid coordinates are emitted
    feats = client.get(f"{API}/map/features", headers=viewer).json()["features"]
    assert [f["properties"]["name"] for f in feats] == ["Port"] and feats[0]["geometry"]["coordinates"] == [-0.1, 51.5]
    # corrections need investigation:write
    body = {"valid_to": "2010-01-01T00:00:00Z", "reason": "registry correction"}
    assert client.post(f"{API}/graph/relationships/{rid}/supersede", headers=viewer, json=body).status_code == 403
    assert (
        client.post(
            f"{API}/graph/relationships/{rid}/supersede", headers=admin, json={"valid_to": "2010-01-01T00:00:00Z"}
        ).status_code
        == 422
    )  # reason required
    # a user with no dataset grant cannot reach it
    dan = login(client, "dan")
    assert client.get(f"{API}/graph/neighbourhood", headers=dan, params={"entity_id": aid}).status_code == 404
    assert client.post(f"{API}/graph/relationships/{rid}/supersede", headers=dan, json=body).status_code == 404
    ok = client.post(f"{API}/graph/relationships/{rid}/supersede", headers=admin, json=body)
    assert ok.status_code == 200, ok.text
    tl = client.get(f"{API}/graph/timeline/{aid}", headers=admin).json()["versions"]
    assert len(tl) == 2
    hubs = client.get(f"{API}/graph/hubs", headers=admin).json()["items"]
    assert hubs and hubs[0]["degree"] >= 1
    st = client.get(f"{API}/graph/stats", headers=admin).json()
    assert st["current_relationships_by_type"]["LOCATED_AT"] == 1
    with sf() as s:
        from atlas.db.models import AuditLog

        assert s.execute(select(AuditLog).where(AuditLog.action == "graph.supersede")).scalars().first() is not None
