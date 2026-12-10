from __future__ import annotations

import hashlib
import json

from atlas.synth.generator import SynthConfig, generate
from atlas.synth.io import FILES, write_world


def _h(cfg: SynthConfig) -> str:
    w = generate(cfg)
    return hashlib.sha256(json.dumps(w.sources, sort_keys=True, default=str).encode()).hexdigest()


def test_deterministic_and_seed_sensitive() -> None:
    a = SynthConfig(seed=7, scale=0.02).scaled()
    assert _h(a) == _h(SynthConfig(seed=7, scale=0.02).scaled())
    assert _h(a) != _h(SynthConfig(seed=8, scale=0.02).scaled())


def test_world_properties() -> None:
    cfg = SynthConfig(seed=3, scale=0.02).scaled()
    w = generate(cfg)
    kinds = w.stats()["true_entities"]
    assert kinds["Person"] == cfg.n_persons and kinds["Location"] == cfg.n_locations
    # every source record id is globally unique and has ground truth where it describes an entity
    ids = [r["record_id"] for rows in w.sources.values() for r in rows if "record_id" in r]
    assert len(ids) == len(set(ids))
    # duplicates exist: more person records than true persons
    assert len(w.sources["civil_registry"]) + len(w.sources["hr_feed"]) > cfg.n_persons
    assert w.planted_anomalies, "planted anomalies must be recorded for later evaluation"
    assert {a["type"] for a in w.planted_anomalies} == {
        "hub_director",
        "ownership_cycle_shared_address",
        "relationship_burst",
        "supplier_concentration",
        "transaction_round_trip",
    }


def test_write_world_files(tmp_path) -> None:  # type: ignore[no-untyped-def]
    w = generate(SynthConfig(seed=1, scale=0.02).scaled())
    manifest = write_world(w, tmp_path)
    for fname, _fmt in FILES.values():
        assert (tmp_path / fname).exists()
    assert (tmp_path / "truth.json").exists()
    assert "SYNTHETIC" in json.dumps(manifest).upper()
