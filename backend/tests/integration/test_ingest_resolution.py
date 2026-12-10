"""End-to-end: synthetic world → ingestion pipeline → entity resolution → analyst decisions (SQLite, small scale)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

import atlas.db.models as M
from atlas.core.config import Settings
from atlas.db.base import Base
from atlas.db.session import make_engine
from atlas.ingest.service import plan_synthetic, run_plan
from atlas.ontology.service import ensure_default_ontology
from atlas.resolution import service as er
from atlas.synth.generator import SynthConfig


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[sessionmaker[Session], str]]:
    root = tmp_path_factory.mktemp("w")
    url = f"sqlite:///{root / 'w.db'}"
    settings = Settings(env="test", database_url=url, data_dir=str(root / "data"), log_json=False, log_level="WARNING")
    eng = make_engine(url)
    Base.metadata.create_all(eng)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    with sf() as db:
        ensure_default_ontology(db)
        db.commit()
        specs, _ = plan_synthetic(db, settings, SynthConfig(seed=5, scale=0.05).scaled(), user_id=None)
        ds_id = db.execute(select(M.Dataset.id)).scalar_one()
        db.commit()
    run_plan(sf, settings, specs)
    with sf() as db:
        er.run_resolution(db, ds_id, seed=0)
        db.commit()
    yield sf, ds_id
    eng.dispose()


def test_all_jobs_succeed_with_provenance(world) -> None:  # type: ignore[no-untyped-def]
    sf, _ = world
    with sf() as db:
        jobs = db.execute(select(M.IngestionJob)).scalars().all()
        assert jobs and all(j.status == "SUCCEEDED" for j in jobs), [(j.status, j.error_summary) for j in jobs]
        assert all(j.records_total == j.records_accepted + j.records_rejected + j.records_duplicate for j in jobs)
        scored = [j for j in jobs if (j.config or {}).get("mapping", {}).get("kind") != "document"]
        assert scored and all(j.quality_score is not None and 0 <= j.quality_score <= 1 for j in scored)
        # provenance: every raw record names its source and ingestion time; entities are SYNTHETIC-labelled
        assert db.scalar(select(func.count()).select_from(M.RawRecord).where(M.RawRecord.ingested_at.is_(None))) == 0
        assert db.scalar(select(func.count()).select_from(M.Entity).where(M.Entity.origin != "SYNTHETIC")) == 0
        assert db.scalar(select(func.count()).select_from(M.Relationship)) > 0
        # ingested assertions are not claimed verified
        assert db.scalar(select(func.count()).select_from(M.Entity).where(M.Entity.epistemic_status == "VERIFIED")) == 0


def test_document_references_are_inferred_with_documented_confidence(world) -> None:  # type: ignore[no-untyped-def]
    sf, _ = world
    with sf() as db:
        refs = db.execute(select(M.Relationship).where(M.Relationship.rel_type == "REFERENCES")).scalars().all()
        assert refs
        assert all(r.epistemic_status == "INFERRED" for r in refs)
        assert all(0 < (r.confidence or 0) <= 1 for r in refs)
        assert all((r.confidence_method or "").startswith("gazetteer_uniform_over_name_matches") for r in refs)
        assert all(abs(r.confidence - 1 / r.properties["x_candidates"]) < 1e-5 for r in refs)


def test_er_quality_vs_ground_truth(world) -> None:  # type: ignore[no-untyped-def]
    sf, ds = world
    with sf() as db:
        summary = er.run_resolution(db, ds, seed=0)
        for fam, floor_p, floor_r in (("person", 0.95, 0.85), ("org", 0.95, 0.85)):
            ev = summary["families"][fam]["evaluation_vs_synthetic_truth"]
            at = next(t for t in ev["thresholds"] if t["threshold"] == 0.5)
            assert at["precision"] >= floor_p, (fam, at)
            assert at["recall_vs_all_true_pairs"] >= floor_r, (fam, at)
            assert summary["families"][fam]["auto_merged"] == 0
        db.rollback()


def test_candidates_persisted_and_rerun_is_idempotent(world) -> None:  # type: ignore[no-untyped-def]
    sf, ds = world
    with sf() as db:
        n1 = db.scalar(select(func.count()).select_from(M.ERCandidate))
        assert n1 and n1 > 0
        c = db.execute(select(M.ERCandidate)).scalars().first()
        assert c is not None and c.entity_a_id < c.entity_b_id and c.explanation
        out = er.run_resolution(db, ds, seed=0)
        db.flush()
        assert db.scalar(select(func.count()).select_from(M.ERCandidate)) == n1  # no duplicates on re-run
        assert sum(f["persisted"]["created"] for f in out["families"].values()) == 0
        db.rollback()


def test_confirm_merge_revert_cycle_and_decisions_survive_rerun(world) -> None:  # type: ignore[no-untyped-def]
    sf, ds = world
    with sf() as db:
        c = (
            db.execute(
                select(M.ERCandidate).where(M.ERCandidate.status == "PENDING").order_by(M.ERCandidate.posterior.desc())
            )
            .scalars()
            .first()
        )
        assert c is not None
        merge = er.decide(db, c, "CONFIRM", "u1", "same person")
        assert merge is not None
        loser = db.get(M.Entity, merge.merged_id)
        assert loser is not None and loser.merged_into_id == merge.survivor_id
        with pytest.raises(Exception, match="already"):
            er.decide(db, c, "REJECT", "u1", None)  # a confirmed decision cannot be silently flipped
        er.run_resolution(db, ds, seed=0)
        db.flush()
        assert db.get(M.ERCandidate, c.id).status == "CONFIRMED"  # type: ignore[union-attr]
        er.revert_merge(db, merge.id, "u1")
        db.flush()
        assert db.get(M.Entity, merge.merged_id).merged_into_id is None  # type: ignore[union-attr]
        assert db.get(M.ERCandidate, c.id).status == "PENDING"  # type: ignore[union-attr]
        with pytest.raises(Exception, match="already reverted"):
            er.revert_merge(db, merge.id, "u1")
        db.rollback()


def test_merge_chain_resolves_to_root(world) -> None:  # type: ignore[no-untyped-def]
    sf, _ = world
    with sf() as db:
        ents = db.execute(select(M.Entity).where(M.Entity.entity_type == "Person").limit(3)).scalars().all()
        a, b, c = ents
        b.merged_into_id = a.id
        c.merged_into_id = b.id
        db.flush()
        assert er.root(db, c.id).id == a.id
        db.rollback()
