"""Run detectors over a dataset, persist anomalies (re-run safe) and evaluate against planted ground truth (SYNTHETIC only)."""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.db.models import Anomaly, Dataset, ModelEvaluation, SyntheticTruth
from atlas.detect.detectors import DETECTORS, Finding
from atlas.detect.graphdata import GraphData, load

# which detector is *expected* to find which planted anomaly type (for evaluation)
PLANTED_TO_METHOD = {
    "ownership_cycle_shared_address": "ownership_cycle",
    "hub_director": "hub_director",
    "supplier_concentration": "supplier_concentration",
    "relationship_burst": "relationship_burst",
    "transaction_round_trip": "transaction_round_trip",
}


def run_detection(db: Session, dataset_id: str, methods: list[str] | None = None) -> dict[str, Any]:
    ds = db.get(Dataset, dataset_id)
    assert ds is not None
    t0 = time.perf_counter()
    g = load(db, frozenset({dataset_id}))
    stats: dict[str, Any] = {
        "entities": len(g.entities),
        "edges": len(g.edges),
        "load_s": round(time.perf_counter() - t0, 2),
        "methods": {},
    }
    prefix = f"{dataset_id}:"
    findings: list[Finding] = []
    for name, fn in DETECTORS.items():
        if methods and name not in methods:
            continue
        t = time.perf_counter()
        fs = fn(g)
        findings += fs
        stats["methods"][name] = {"flagged": len(fs), "seconds": round(time.perf_counter() - t, 2)}
    # re-run safety: drop this dataset's still-NEW anomalies for the methods we ran, keep reviewed ones, skip duplicates of reviewed ones
    ran = {f.method for f in findings} | set(stats["methods"])
    existing = db.execute(select(Anomaly).where(Anomaly.method.in_(ran))).scalars().all()
    reviewed_keys = set()
    for a in existing:
        k = (a.observations or [{}])[0].get("key", "")
        if not str(k).startswith(prefix):
            continue
        if a.status == "NEW":
            db.delete(a)
        else:
            reviewed_keys.add(k)
    created = 0
    for f in findings:
        key = prefix + f.key
        if key in reviewed_keys:
            continue
        obs = [dict(f.observations[0], key=key)] + f.observations[1:]
        db.add(
            Anomaly(
                method=f.method,
                severity=f.severity,
                confidence=None,
                confidence_method=None,
                explanation=f.explanation,
                entities=f.entities,
                observations=obs,
                origin=ds.origin,
            )
        )
        created += 1
    stats["created"] = created
    ev = evaluate(db, dataset_id, g, findings)
    if ev:
        stats["evaluation_vs_planted_synthetic"] = ev
        for typ, v in ev["by_type"].items():
            db.add(
                ModelEvaluation(
                    model="anomaly-detectors",
                    version="1",
                    metric=f"{typ}:recall",
                    value=v["recall"],
                    dataset="synthetic-truth",
                    detail=v,
                )
            )
    stats["seconds"] = round(time.perf_counter() - t0, 2)
    return stats


def planted(db: Session, dataset_id: str) -> list[dict[str, Any]]:
    row = (
        db.execute(
            select(ModelEvaluation)
            .where(ModelEvaluation.model == "synthetic-ground-truth", ModelEvaluation.dataset == dataset_id)
            .order_by(ModelEvaluation.id.desc())
        )
        .scalars()
        .first()
    )
    return list((row.detail or {}).get("planted", [])) if row else []


def evaluate(db: Session, dataset_id: str, g: GraphData, findings: list[Finding]) -> dict[str, Any] | None:
    plant = planted(db, dataset_id)
    if not plant:
        return None
    t2e: dict[str, set[str]] = {}
    for eid, tid in db.execute(select(SyntheticTruth.entity_id, SyntheticTruth.true_id)):
        if eid in g.merged_to:
            t2e.setdefault(tid, set()).add(g.root(eid))
    by_type: dict[str, Any] = {}
    flagged_by_method: dict[str, list[Finding]] = {}
    for f in findings:
        flagged_by_method.setdefault(f.method, []).append(f)
    for typ, method in PLANTED_TO_METHOD.items():
        items = [p for p in plant if p["type"] == typ]
        if not items:
            continue
        hit = 0
        for p in items:
            truth_entities = set().union(*(t2e.get(t, set()) for t in p["truth_ids"]))
            if any(set(f.entities) & truth_entities for f in flagged_by_method.get(method, [])):
                hit += 1
        # precision: of this method's flags, how many touch ANY planted anomaly of this type
        all_truth = set().union(*(t2e.get(t, set()) for p in items for t in p["truth_ids"]))
        fl = flagged_by_method.get(method, [])
        prec_hits = sum(1 for f in fl if set(f.entities) & all_truth)
        by_type[typ] = {
            "method": method,
            "planted": len(items),
            "found": hit,
            "recall": round(hit / len(items), 4),
            "flagged": len(fl),
            "flagged_touching_planted": prec_hits,
            "precision": round(prec_hits / len(fl), 4) if fl else None,
        }
    return {
        "by_type": by_type,
        "caveat": "Planted anomalies are generated by the same code family as the data; 'not planted' flags may still be genuine outliers.",
    }
