"""Entity-resolution engine: standardise → block → compare → score (Fellegi–Sunter) → explain → evaluate."""

from __future__ import annotations

import random
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from atlas.resolution.blocking import BlockingStats, candidate_pairs
from atlas.resolution.compare import SPECS
from atlas.resolution.fs import FSModel, Pattern, fit
from atlas.resolution.records import Rec

IDENTIFIER_DISAGREE_CAP = {"national_id": 0.05, "registration_id": 0.05}  # max P(disagree | match); see fs.py docstring
REVIEW_MIN_POSTERIOR = 0.2  # candidates below this are scored but not queued for analysts


def compare_pair(family: str, a: Rec, b: Rec) -> Pattern:
    return tuple(cmp(a, b) for _, cmp, _ in SPECS[family])


@dataclass
class Scored:
    i: int
    j: int
    pattern: Pattern
    weight: float
    posterior: float
    keys: list[str]


@dataclass
class FamilyResult:
    family: str
    model: FSModel
    scored: list[Scored]
    blocking: BlockingStats
    recs: list[Rec]
    timings: dict[str, float] = field(default_factory=dict)


def resolve_family(
    recs: list[Rec], family: str, *, seed: int = 0, max_block: int = 200, n_random: int = 10_000
) -> FamilyResult:
    t0 = time.perf_counter()
    pairs, bstats = candidate_pairs(recs, max_block)
    t1 = time.perf_counter()
    blocked: Counter[Pattern] = Counter()
    patterns: dict[tuple[int, int], Pattern] = {}
    for (i, j), _keys in pairs.items():
        pat = compare_pair(family, recs[i], recs[j])
        patterns[(i, j)] = pat
        blocked[pat] += 1
    t2 = time.perf_counter()
    rng = random.Random(seed)
    rand: Counter[Pattern] = Counter()
    n = len(recs)
    for _ in range(min(n_random, n * (n - 1) // 2)):
        i, j = rng.sample(range(n), 2)
        rand[compare_pair(family, recs[i], recs[j])] += 1
    specs = [(name, labels) for name, _, labels in SPECS[family]]
    model = fit(family, specs, blocked, rand, m_disagree_caps=IDENTIFIER_DISAGREE_CAP)
    t3 = time.perf_counter()
    cache: dict[Pattern, tuple[float, float]] = {}
    scored: list[Scored] = []
    for (i, j), pat in patterns.items():
        if pat not in cache:
            w = model.total_weight(pat)
            cache[pat] = (w, model.posterior_from_weight(w))
        w, post = cache[pat]
        scored.append(Scored(i, j, pat, w, post, pairs[(i, j)]))
    t4 = time.perf_counter()
    return FamilyResult(
        family,
        model,
        scored,
        bstats,
        recs,
        {
            "blocking_s": t1 - t0,
            "compare_blocked_s": t2 - t1,
            "compare_random_and_fit_s": t3 - t2,
            "score_s": t4 - t3,
            "total_s": t4 - t0,
        },
    )


# ------------------------------------------------------------------ explanation
def _display(r: Rec, fieldname: str) -> str | None:
    match fieldname:
        case "name" | "title":
            return r.name
        case "date_of_birth":
            return r.dob.isoformat() if r.dob else None
        case "national_id":
            return r.nid
        case "registration_id":
            return r.reg
        case "email":
            return r.email
        case "phone":
            return r.phone
        case "address":
            return " ".join(r.addr) or None
        case "country":
            return r.country
        case "sector":
            return r.sector
        case "distance":
            return f"{r.lat:.4f}, {r.lon:.4f}" if r.lat is not None else None
    return None


def explain(model: FSModel, a: Rec, b: Rec, pattern: Pattern, keys: list[str]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for f, lv in zip(model.fields, pattern, strict=True):
        if lv is None:
            rows.append(
                {
                    "field": f.name,
                    "a": _display(a, f.name),
                    "b": _display(b, f.name),
                    "level": None,
                    "label": "missing on at least one side",
                    "m": None,
                    "u": None,
                    "weight_log2": 0.0,
                    "effect": "no evidence",
                }
            )
        else:
            w = f.weight(lv)
            rows.append(
                {
                    "field": f.name,
                    "a": _display(a, f.name),
                    "b": _display(b, f.name),
                    "level": lv,
                    "label": f.labels[lv],
                    "m": round(f.m[lv], 5),
                    "u": round(f.u[lv], 5),
                    "weight_log2": round(w, 3),
                    "effect": "supports match" if w > 0.5 else "supports non-match" if w < -0.5 else "weak/neutral",
                }
            )
    total = model.total_weight(pattern)
    post = model.posterior_from_weight(total)
    pro = sorted((r for r in rows if r["weight_log2"] > 0.5), key=lambda r: -r["weight_log2"])
    con = sorted((r for r in rows if r["weight_log2"] < -0.5), key=lambda r: r["weight_log2"])
    summary = (
        f"Posterior {post:.3f} = 1/(1+2^-(Σweights {total:+.2f} + prior log-odds {model.prior_log2_odds:+.2f})). "
        + (
            "Evidence for same entity: "
            + ", ".join(f"{r['field']} ({r['label']}, {r['weight_log2']:+.1f})" for r in pro[:3])
            + ". "
            if pro
            else "No field strongly supports a match. "
        )
        + (
            "Evidence against: "
            + ", ".join(f"{r['field']} ({r['label']}, {r['weight_log2']:+.1f})" for r in con[:3])
            + "."
            if con
            else "No field contradicts a match."
        )
    )
    missing = [r["field"] for r in rows if r["level"] is None]
    return {
        "model_version": model.version,
        "family": model.family,
        "posterior": round(post, 6),
        "total_weight_log2": round(total, 3),
        "prior": round(model.prior, 6),
        "prior_log2_odds": round(model.prior_log2_odds, 3),
        "fields": rows,
        "summary": summary,
        "blocking_keys": sorted(set(keys)),
        "missing_fields": missing,
        "caveats": [
            "Field independence is assumed; correlated fields can inflate the posterior.",
            "Posterior is conditional on this pair being a blocking candidate (prior estimated by EM on candidates).",
            "Homonyms (different people sharing a name) are only separated by the other fields."
            + (f" Missing: {', '.join(missing)}." if missing else ""),
        ],
    }


# ------------------------------------------------------------------ evaluation vs labelled truth
def evaluate(
    result: FamilyResult, truth: dict[str, str], thresholds: tuple[float, ...] = (0.5, 0.9, 0.95, 0.99)
) -> dict[str, Any]:
    """Measure the model against ground truth. Only meaningful for synthetic data (labels come from the generator)."""
    recs = result.recs
    labelled = [r.id in truth for r in recs]
    groups: Counter[str] = Counter(truth[r.id] for r in recs if r.id in truth)
    total_true = sum(c * (c - 1) // 2 for c in groups.values())
    y: list[tuple[float, bool]] = []
    for s in result.scored:
        a, b = recs[s.i], recs[s.j]
        if a.id in truth and b.id in truth:
            y.append((s.posterior, truth[a.id] == truth[b.id]))
    cand_true = sum(1 for _, t in y if t)
    out: dict[str, Any] = {
        "labelled_records": sum(labelled),
        "true_pairs": total_true,
        "candidate_pairs": len(y),
        "candidate_true_pairs": cand_true,
        "blocking_recall": round(cand_true / total_true, 4) if total_true else None,
        "thresholds": [],
    }
    for t in thresholds:
        tp = sum(1 for p, truth_ in y if p >= t and truth_)
        pred = sum(1 for p, _ in y if p >= t)
        prec = tp / pred if pred else None
        rec_all = tp / total_true if total_true else None
        out["thresholds"].append(
            {
                "threshold": t,
                "predicted": pred,
                "true_positive": tp,
                "precision": round(prec, 4) if prec is not None else None,
                "recall_vs_all_true_pairs": round(rec_all, 4) if rec_all is not None else None,
                "recall_vs_blocked_true_pairs": round(tp / cand_true, 4) if cand_true else None,
                "f1": round(2 * prec * rec_all / (prec + rec_all), 4) if prec and rec_all else None,
            }
        )
    bins = [[0, 0.0, 0] for _ in range(10)]  # n, sum_pred, n_true
    for p, truth_ in y:
        k = min(9, int(p * 10))
        bins[k][0] += 1
        bins[k][1] += p
        bins[k][2] += truth_
    n = len(y)
    out["calibration"] = {
        "bins": [
            {
                "range": [i / 10, (i + 1) / 10],
                "n": c,
                "mean_predicted": round(sp / c, 4) if c else None,
                "observed_match_rate": round(nt / c, 4) if c else None,
            }
            for i, (c, sp, nt) in enumerate(bins)
        ],
        "brier": round(sum((p - truth_) ** 2 for p, truth_ in y) / n, 5) if n else None,
        "ece": round(sum(abs(sp / c - nt / c) * c for c, sp, nt in bins if c) / n, 5) if n else None,
        "ece_candidates_p_gt_0.01": _ece_above(y, 0.01),
    }
    return out


def _ece_above(y: list[tuple[float, bool]], lo: float) -> float | None:
    sel = [(p, t) for p, t in y if p >= lo]
    if not sel:
        return None
    bins: dict[int, list[float]] = {}
    for p, t in sel:
        b = bins.setdefault(min(9, int(p * 10)), [0, 0.0, 0.0])
        b[0] += 1
        b[1] += p
        b[2] += t
    return round(sum(abs(sp - nt) for c, sp, nt in bins.values()) / len(sel), 5)
