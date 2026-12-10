"""Persistence and analyst workflow for entity resolution."""

from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from atlas.core.errors import ConflictError, NotFoundError
from atlas.core.ids import new_id, utcnow
from atlas.db.models import Entity, ERCandidate, ERMerge, ModelEvaluation, SyntheticTruth
from atlas.resolution.engine import REVIEW_MIN_POSTERIOR, FamilyResult, evaluate, explain, resolve_family
from atlas.resolution.records import Rec, to_rec

MODEL_NAME = "er-fellegi-sunter"


def load_records(db: Session, dataset_id: str) -> dict[str, list[Rec]]:
    by_family: dict[str, list[Rec]] = defaultdict(list)
    q = select(Entity.id, Entity.entity_type, Entity.canonical_name, Entity.attributes).where(
        Entity.dataset_id == dataset_id, Entity.merged_into_id.is_(None)
    )
    for eid, et, name, attrs in db.execute(q):
        r = to_rec(eid, et, name, attrs)
        if r is not None:
            by_family[r.family].append(r)
    return by_family


def _persist(db: Session, res: FamilyResult, store_min: float) -> dict[str, int]:
    recs = res.recs
    wanted = [s for s in res.scored if s.posterior >= store_min]
    ids = {recs[s.i].id for s in wanted} | {recs[s.j].id for s in wanted}
    existing: dict[tuple[str, str], tuple[str, str]] = {}
    if ids:
        for cid, xa, xb, st in db.execute(
            select(ERCandidate.id, ERCandidate.entity_a_id, ERCandidate.entity_b_id, ERCandidate.status).where(
                ERCandidate.entity_a_id.in_(ids)
            )
        ):
            existing[(xa, xb)] = (cid, st)
    created = updated = kept = 0
    rows: list[dict[str, Any]] = []
    now = utcnow()
    for s in wanted:
        a, b = recs[s.i], recs[s.j]
        ka, kb = (a, b) if a.id < b.id else (b, a)
        ex = existing.get((ka.id, kb.id))
        expl = explain(res.model, ka, kb, s.pattern if a.id < b.id else s.pattern, s.keys)  # comparators are symmetric
        if ex is None:
            rows.append(
                {
                    "id": new_id(),
                    "entity_a_id": ka.id,
                    "entity_b_id": kb.id,
                    "score": round(s.weight, 4),
                    "posterior": round(s.posterior, 6),
                    "status": "PENDING",
                    "model_version": res.model.version,
                    "explanation": expl,
                    "created_at": now,
                }
            )
            created += 1
        elif ex[1] == "PENDING":
            db.execute(
                update(ERCandidate)
                .where(ERCandidate.id == ex[0])
                .values(
                    score=round(s.weight, 4),
                    posterior=round(s.posterior, 6),
                    model_version=res.model.version,
                    explanation=expl,
                )
            )
            updated += 1
        else:
            kept += 1  # analyst decisions are never overwritten by a re-run
    for i in range(0, len(rows), 2000):
        db.execute(insert(ERCandidate), rows[i : i + 2000])
    return {"created": created, "updated": updated, "kept_decided": kept}


def run_resolution(
    db: Session, dataset_id: str, *, seed: int = 0, store_min: float = REVIEW_MIN_POSTERIOR, max_block: int = 200
) -> dict[str, Any]:
    t0 = time.perf_counter()
    truth = dict(
        db.execute(
            select(SyntheticTruth.entity_id, SyntheticTruth.true_id)
            .join(Entity, Entity.id == SyntheticTruth.entity_id)
            .where(Entity.dataset_id == dataset_id)
        ).all()
    )
    out: dict[str, Any] = {"families": {}}
    for family, recs in load_records(db, dataset_id).items():
        if len(recs) < 2:
            continue
        res = resolve_family(recs, family, seed=seed, max_block=max_block)
        persisted = _persist(db, res, store_min)
        fam: dict[str, Any] = {
            "records": len(recs),
            "candidate_pairs": res.blocking.candidate_pairs,
            "blocking": {
                "blocks": res.blocking.blocks,
                "skipped_blocks": res.blocking.skipped_blocks,
                "skipped_records": res.blocking.skipped_records,
                "skipped_examples": res.blocking.skipped_keys,
            },
            "model": res.model.to_dict(),
            "model_version": res.model.version,
            "timings_s": {k: round(v, 3) for k, v in res.timings.items()},
            "persisted": persisted,
            "stored_above_posterior": store_min,
            "auto_merged": 0,
        }
        if truth:
            ev = evaluate(res, truth)
            fam["evaluation_vs_synthetic_truth"] = ev
            at = next((t for t in ev["thresholds"] if t["threshold"] == 0.5), None)
            for metric, val in (
                ("brier", ev["calibration"]["brier"]),
                ("ece", ev["calibration"]["ece"]),
                ("blocking_recall", ev["blocking_recall"]),
                ("precision@0.5", at and at["precision"]),
                ("recall@0.5", at and at["recall_vs_all_true_pairs"]),
                ("f1@0.5", at and at["f1"]),
            ):
                if val is not None:
                    db.add(
                        ModelEvaluation(
                            model=MODEL_NAME,
                            version=res.model.version,
                            metric=f"{family}:{metric}",
                            value=float(val),
                            dataset="synthetic-truth",
                            detail={},
                        )
                    )
        db.add(
            ModelEvaluation(
                model=MODEL_NAME,
                version=res.model.version,
                metric=f"{family}:em_prior",
                value=res.model.prior,
                dataset=dataset_id,
                detail=res.model.to_dict(),
            )
        )
        out["families"][family] = fam
    out["elapsed_s"] = round(time.perf_counter() - t0, 3)
    return out


# ------------------------------------------------------------------ analyst workflow
def root(db: Session, entity_id: str) -> Entity:
    e = db.get(Entity, entity_id)
    if e is None:
        raise NotFoundError("entity not found")
    seen = {e.id}
    while e.merged_into_id:
        nxt = db.get(Entity, e.merged_into_id)
        if nxt is None or nxt.id in seen:  # defensive: never loop
            break
        seen.add(nxt.id)
        e = nxt
    return e


def decide(db: Session, cand: ERCandidate, decision: str, user: str, note: str | None) -> ERMerge | None:
    if cand.status in ("CONFIRMED", "REJECTED") and decision != "DEFER":
        raise ConflictError(f"candidate already {cand.status.lower()}")
    cand.decided_by, cand.decided_at, cand.decision_note = user, utcnow(), note
    if decision == "REJECT":
        cand.status = "REJECTED"
        return None
    if decision == "DEFER":
        cand.status = "DEFERRED"
        return None
    cand.status = "CONFIRMED"
    ra, rb = root(db, cand.entity_a_id), root(db, cand.entity_b_id)
    if ra.id == rb.id:
        return None  # already in the same cluster through other merges
    # survivor = the richer record (more attributes); ties broken by id for determinism
    survivor, loser = sorted((ra, rb), key=lambda e: (-len(e.attributes or {}), e.id))
    loser.merged_into_id = survivor.id
    m = ERMerge(survivor_id=survivor.id, merged_id=loser.id, candidate_id=cand.id, created_by=user)
    db.add(m)
    db.flush()
    return m


def revert_merge(db: Session, merge_id: str, user: str) -> None:
    m = db.get(ERMerge, merge_id)
    if m is None:
        raise NotFoundError("merge not found")
    if m.reverted_at is not None:
        raise ConflictError("merge already reverted")
    loser = db.get(Entity, m.merged_id)
    if loser is not None:
        loser.merged_into_id = None
    m.reverted_at = utcnow()
    if m.candidate_id:
        c = db.get(ERCandidate, m.candidate_id)
        if c is not None:
            c.status = "PENDING"
            c.decision_note = f"{c.decision_note or ''} [merge reverted by {user}]".strip()


def run_resolution_job(sf: Any, run_id: str) -> None:
    """Background entry point: executes an ERRun row, recording success or failure on it."""
    from atlas.db.models import ERRun

    with sf() as db:
        run = db.get(ERRun, run_id)
        if run is None:
            return
        run.status = "RUNNING"
        db.commit()
        p = dict(run.params)
        dataset_id = run.dataset_id
    try:
        with sf() as db:
            summary = run_resolution(
                db, dataset_id, seed=int(p.get("seed", 0)), store_min=float(p.get("store_min", REVIEW_MIN_POSTERIOR))
            )
            r = db.get(ERRun, run_id)
            assert r is not None
            r.status, r.summary, r.finished_at = "SUCCEEDED", summary, utcnow()
            db.commit()
    except Exception as exc:  # recorded, not swallowed: surfaced via GET /resolution/runs/{id}
        with sf() as db:
            r = db.get(ERRun, run_id)
            if r is not None:
                r.status, r.error, r.finished_at = "FAILED", f"{type(exc).__name__}: {exc}"[:2000], utcnow()
                db.commit()
        raise
