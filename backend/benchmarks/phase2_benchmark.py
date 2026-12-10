"""Phase 2 benchmark: full-scale synthetic generation -> ingestion -> entity resolution, with evaluation vs ground truth.

Usage:  python benchmarks/phase2_benchmark.py --db sqlite:///bench.db --scale 1.0 --seed 42 --out bench.json

Everything reported is measured by this script on the machine it runs on; nothing is hard-coded. Accuracy numbers are
against SYNTHETIC ground truth only and do not predict accuracy on real data.
"""

from __future__ import annotations

import argparse
import json
import platform
import resource
import tempfile
import time
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

import atlas.db.models as M
from atlas.core.config import Settings
from atlas.db.base import Base
from atlas.db.session import make_engine
from atlas.ingest.service import plan_synthetic, run_plan
from atlas.ontology.service import ensure_default_ontology
from atlas.resolution import service as er
from atlas.synth.generator import SynthConfig, generate


def rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)  # Linux: KiB


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="sqlite:///bench.db")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="bench.json")
    a = ap.parse_args()

    res: dict[str, Any] = {
        "machine": {"python": platform.python_version(), "platform": platform.platform()},
        "db": a.db.split("://")[0],
        "scale": a.scale,
        "seed": a.seed,
    }
    cfg = SynthConfig(seed=a.seed, scale=a.scale).scaled()

    t = time.perf_counter()
    world = generate(cfg)
    res["generate"] = {"seconds": round(time.perf_counter() - t, 2), **world.stats()}

    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(env="test", database_url=a.db, data_dir=tmp, log_json=False, log_level="ERROR")
        eng = make_engine(a.db)
        Base.metadata.drop_all(eng)
        Base.metadata.create_all(eng)
        sf = sessionmaker(bind=eng, expire_on_commit=False)
        with sf() as db:
            ensure_default_ontology(db)
            db.commit()
            specs, _ = plan_synthetic(db, settings, cfg, user_id=None)
            ds_id = db.execute(select(M.Dataset.id)).scalar_one()
            db.commit()
        t = time.perf_counter()
        run_plan(sf, settings, specs)
        wall = time.perf_counter() - t
        with sf() as db:
            jobs = db.execute(select(M.IngestionJob)).scalars().all()
            total = sum(j.records_total for j in jobs)
            res["ingest"] = {
                "seconds": round(wall, 2),
                "records": total,
                "records_per_s": round(total / wall, 1),
                "accepted": sum(j.records_accepted for j in jobs),
                "rejected": sum(j.records_rejected for j in jobs),
                "failed_jobs": sum(1 for j in jobs if j.status != "SUCCEEDED"),
                "entities": db.scalar(select(func.count()).select_from(M.Entity)),
                "relationships": db.scalar(select(func.count()).select_from(M.Relationship)),
                "documents": db.scalar(select(func.count()).select_from(M.Document)),
                "raw_records": db.scalar(select(func.count()).select_from(M.RawRecord)),
            }
        with sf() as db:
            t = time.perf_counter()
            out = er.run_resolution(db, ds_id, seed=0)
            db.commit()
            res["resolution"] = {"seconds_total": round(time.perf_counter() - t, 2), "families": {}}
            for fam, v in out["families"].items():
                ev = v["evaluation_vs_synthetic_truth"]
                at = {x["threshold"]: x for x in ev["thresholds"]}
                res["resolution"]["families"][fam] = {
                    "records": v["records"],
                    "candidate_pairs": v["candidate_pairs"],
                    "skipped_blocks": v["blocking"]["skipped_blocks"],
                    "skipped_records": v["blocking"]["skipped_records"],
                    "timings_s": v["timings_s"],
                    "em_prior": round(v["model"]["prior"], 4),
                    "blocking_recall": ev["blocking_recall"],
                    "true_pairs": ev["true_pairs"],
                    "brier": ev["calibration"]["brier"],
                    "ece": ev["calibration"]["ece"],
                    "at_0.5": {k: at[0.5][k] for k in ("precision", "recall_vs_all_true_pairs", "f1")},
                    "at_0.9": {k: at[0.9][k] for k in ("precision", "recall_vs_all_true_pairs", "f1")},
                    "candidates_for_review": v["persisted"]["created"],
                }
        eng.dispose()
    res["peak_rss_mb"] = rss_mb()
    Path(a.out).write_text(json.dumps(res, indent=2, default=str))
    print(json.dumps(res, indent=2, default=str))


if __name__ == "__main__":
    main()
