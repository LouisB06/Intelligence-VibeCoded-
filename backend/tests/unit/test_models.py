"""Database-level invariants (constraints), exercised on SQLite."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from atlas.db.models import (
    Dataset,
    DataSource,
    Entity,
    Relationship,
    SimulationRun,
    SimulationScenario,
)

T0 = datetime(2024, 1, 1, tzinfo=UTC)


@pytest.fixture()
def world(db: Session) -> tuple[Dataset, Entity, Entity]:
    ds = Dataset(name="synthetic-core", origin="SYNTHETIC")
    db.add(ds)
    db.flush()
    a = Entity(entity_type="Person", canonical_name="A", dataset_id=ds.id, origin="SYNTHETIC")
    b = Entity(entity_type="Company", canonical_name="B", dataset_id=ds.id, origin="SYNTHETIC")
    db.add_all([a, b])
    db.flush()
    return ds, a, b


def _rel(ds: Dataset, a: Entity, b: Entity, **kw):  # type: ignore[no-untyped-def]
    return Relationship(rel_type="OWNS", source_entity_id=a.id, target_entity_id=b.id, dataset_id=ds.id, **kw)


def test_naive_datetime_rejected(db: Session, world) -> None:  # type: ignore[no-untyped-def]
    ds, a, b = world
    db.add(_rel(ds, a, b, valid_from=datetime(2020, 1, 1)))
    with pytest.raises(Exception, match="naive datetime"):
        db.flush()


def test_timestamps_roundtrip_as_utc(db: Session, world) -> None:  # type: ignore[no-untyped-def]
    ds, a, b = world
    r = _rel(ds, a, b, valid_from=T0)
    db.add(r)
    db.commit()
    db.expire_all()
    assert db.get(Relationship, r.id).valid_from == T0  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "kw",
    [
        {"valid_from": T0, "valid_to": T0 - timedelta(days=1)},  # interval inverted
        {"confidence": 1.5, "confidence_method": "m"},  # out of range
        {"confidence": 0.5},  # confidence without method
        {"epistemic_status": "PROBABLY"},  # outside vocabulary
        {"origin": "REAL"},  # outside vocabulary
        {"recorded_at": T0, "superseded_at": T0 - timedelta(days=1)},  # superseded before recorded
    ],
)
def test_relationship_constraints(db: Session, world, kw) -> None:  # type: ignore[no-untyped-def]
    ds, a, b = world
    db.add(_rel(ds, a, b, **kw))
    with pytest.raises(IntegrityError):
        db.flush()


def test_simulation_runs_must_be_flagged_simulated(db: Session) -> None:
    sc = SimulationScenario(name="s", network={})
    db.add(sc)
    db.flush()
    db.add(SimulationRun(scenario_id=sc.id, results={}, params_hash="x", simulated=False))
    with pytest.raises(IntegrityError):
        db.flush()


def test_source_reliability_prior_must_be_positive(db: Session) -> None:
    db.add(DataSource(name="s", kind="CSV", reliability_alpha=0.0))
    with pytest.raises(IntegrityError):
        db.flush()
