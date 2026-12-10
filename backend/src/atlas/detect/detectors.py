"""Anomaly detectors. Every method is deterministic, documented and reports a *score*, never an invented probability.

A flag means "statistically or structurally unusual", NOT "wrongdoing": legitimate cross-holdings, busy directors and
large suppliers exist. Severity is a documented rule of the score (see each detector), not a calibrated risk.
Detection quality is measured against planted ground truth on SYNTHETIC data only (runner.evaluate).
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from atlas.detect.graphdata import Edge, GraphData

Z_THRESHOLD = 3.5  # Iglewicz & Hoaglin (1993): |modified z| > 3.5 flags a potential outlier


@dataclass
class Finding:
    method: str
    severity: str
    explanation: str
    entities: list[str]
    observations: list[dict[str, Any]]
    score: float | None
    key: str
    extra: dict[str, Any] = field(default_factory=dict)


def modified_z(values: list[float]) -> tuple[float, float, list[float]]:
    """Robust z-scores: 0.6745·(x−median)/MAD; falls back to 1.253314·meanAD when MAD = 0 (many ties)."""
    med = statistics.median(values)
    mad = statistics.median(abs(v - med) for v in values)
    if mad > 0:
        return med, mad, [0.6745 * (v - med) / mad for v in values]
    mean_ad = sum(abs(v - med) for v in values) / len(values)
    if mean_ad == 0:
        return med, 0.0, [0.0] * len(values)
    return med, mean_ad, [(v - med) / (1.253314 * mean_ad) for v in values]


def _sev(z: float) -> str:
    return "CRITICAL" if z >= 15 else "HIGH" if z >= 7 else "MEDIUM"


def _sccs(nodes: set[str], adj: dict[str, list[str]]) -> list[list[str]]:
    """Iterative Tarjan strongly-connected components."""
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(adj.get(root, ())))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(adj.get(w, ()))))
                    advanced = True
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                out.append(comp)
    return out


def ownership_cycles(g: GraphData) -> list[Finding]:
    """Strongly connected components (size ≥ 2) of the OWNS graph: circular ownership. HIGH if members share a registered address."""
    adj: dict[str, list[str]] = defaultdict(list)
    nodes: set[str] = set()
    for e in g.edges:
        if e.type == "OWNS":
            adj[e.src].append(e.dst)
            nodes |= {e.src, e.dst}
    out = []
    for comp in _sccs(nodes, adj):
        if len(comp) < 2:
            continue
        addrs = Counter((g.entities[c][2].get("address") or "").strip().lower() for c in comp if g.entities.get(c))
        shared = max((n for a, n in addrs.items() if a), default=0)
        sev = "HIGH" if shared >= 2 else "MEDIUM"
        out.append(
            Finding(
                "ownership_cycle",
                sev,
                f"{len(comp)} entities own each other in a circle ({' → '.join(g.name(c) for c in sorted(comp)[:5])}{'…' if len(comp) > 5 else ''})"
                + (f"; {shared} of them share a registered address" if shared >= 2 else "")
                + ". Circular ownership is structurally unusual; legitimate cross-holdings exist, so this is a lead, not a conclusion.",
                sorted(comp),
                [{"members": len(comp), "members_sharing_address": shared}],
                float(len(comp)),
                "cycle:" + "|".join(sorted(comp)),
            )
        )
    return out


def hub_directors(g: GraphData) -> list[Finding]:
    """Persons whose number of DIRECTS relationships is a robust-z outlier (> 3.5) among directors, and ≥ 5 in absolute terms."""
    deg: Counter[str] = Counter(e.src for e in g.edges if e.type == "DIRECTS")
    if len(deg) < 10:
        return []
    ids = list(deg)
    vals = [float(deg[i]) for i in ids]
    med, spread, zs = modified_z(vals)
    return [
        Finding(
            "hub_director",
            _sev(z),
            f"{g.name(i)} directs {deg[i]} organisations; the median director directs {med:g} (robust z = {z:.1f}). "
            "Directing many entities can be legitimate (professional directors) or indicate nominee arrangements.",
            [i] + [e.dst for e in g.out[i] if e.type == "DIRECTS"][:30],
            [{"directs": deg[i], "median": med, "robust_z": round(z, 2)}],
            round(z, 2),
            f"hub:{i}",
        )
        for i, z in zip(ids, zs, strict=True)
        if z > Z_THRESHOLD and deg[i] >= 5
    ]


def supplier_concentration(g: GraphData) -> list[Finding]:
    """Suppliers whose number of distinct buyers is a robust-z outlier (> 3.5) and ≥ 5. Single points of failure in the supply network."""
    buyers: dict[str, set[str]] = defaultdict(set)
    for e in g.edges:
        if e.type == "SUPPLIES":
            buyers[e.src].add(e.dst)
    if len(buyers) < 10:
        return []
    ids = list(buyers)
    vals = [float(len(buyers[i])) for i in ids]
    med, _, zs = modified_z(vals)
    return [
        Finding(
            "supplier_concentration",
            _sev(z),
            f"{g.name(i)} supplies {len(buyers[i])} distinct buyers (median supplier: {med:g}; robust z = {z:.1f}). "
            "Many dependants on one supplier is a concentration risk, not an irregularity in itself.",
            [i] + sorted(buyers[i])[:30],
            [{"buyers": len(buyers[i]), "median": med, "robust_z": round(z, 2)}],
            round(z, 2),
            f"conc:{i}",
        )
        for i, z in zip(ids, zs, strict=True)
        if z > Z_THRESHOLD and len(buyers[i]) >= 5
    ]


def relationship_bursts(g: GraphData) -> list[Finding]:
    """Per entity and calendar month, the number of new PARTICIPATED_IN relationships (by valid_from). A (entity, month) count that is a
    robust-z outlier (> 3.5) against all non-zero (entity, month) counts and ≥ 10 is a burst."""
    cnt: Counter[tuple[str, str]] = Counter()
    for e in g.edges:
        if e.type == "PARTICIPATED_IN" and isinstance(e.valid_from, datetime):
            cnt[(e.src, f"{e.valid_from:%Y-%m}")] += 1
    if len(cnt) < 10:
        return []
    keys = list(cnt)
    med, _, zs = modified_z([float(cnt[k]) for k in keys])
    return [
        Finding(
            "relationship_burst",
            _sev(z),
            f"{g.name(k[0])} gained {cnt[k]} event participations in {k[1]} (typical (entity, month): {med:g}; robust z = {z:.1f}).",
            [k[0]],
            [{"month": k[1], "count": cnt[k], "median": med, "robust_z": round(z, 2)}],
            round(z, 2),
            f"burst:{k[0]}:{k[1]}",
        )
        for k, z in zip(keys, zs, strict=True)
        if z > Z_THRESHOLD and cnt[k] >= 10
    ]


def transaction_round_trips(g: GraphData, tolerance: float = 0.05) -> list[Finding]:
    """Payments form a payer→payee graph. Transactions are bucketed into chains of similar amounts (successive amounts within ±5 %);
    within each bucket, strongly connected components of 3–8 parties are circular payments of ≈ the same sum. Currency is ignored."""
    payer: dict[str, str] = {}
    payee: dict[str, str] = {}
    for e in g.edges:
        if e.type != "ASSOCIATED_WITH":
            continue
        role = e.props.get("role")
        for tx, other in ((e.src, e.dst), (e.dst, e.src)):
            if g.type(tx) == "Transaction" and g.type(other) != "Transaction":
                if role == "payer":
                    payer[tx] = other
                elif role == "payee":
                    payee[tx] = other
    txs = sorted(
        (float(g.entities[t][2]["amount"]), t)
        for t in payer
        if t in payee and isinstance(g.entities[t][2].get("amount"), (int, float)) and g.entities[t][2]["amount"] > 0
    )
    out: list[Finding] = []
    bucket: list[tuple[float, str]] = []

    def flush() -> None:
        if len(bucket) < 3:
            return
        adj: dict[str, list[str]] = defaultdict(list)
        nodes: set[str] = set()
        for _, t in bucket:
            adj[payer[t]].append(payee[t])
            nodes |= {payer[t], payee[t]}
        for comp in _sccs(nodes, adj):
            if 3 <= len(comp) <= 8:
                members = set(comp)
                txin = [t for _, t in bucket if payer[t] in members and payee[t] in members]
                amt = [a for a, t in bucket if t in txin]
                out.append(
                    Finding(
                        "transaction_round_trip",
                        "HIGH",
                        f"{len(comp)} parties ({', '.join(g.name(c) for c in sorted(comp))}) pay each other in a circle with similar amounts "
                        f"(≈{statistics.median(amt):,.0f}, spread {min(amt):,.0f}–{max(amt):,.0f}). Circular payments of one sum can indicate round-tripping "
                        "but also netting or refunds.",
                        sorted(comp) + txin,
                        [
                            {
                                "parties": len(comp),
                                "transactions": len(txin),
                                "median_amount": round(statistics.median(amt), 2),
                            }
                        ],
                        float(len(comp)),
                        "rt:" + "|".join(sorted(comp)),
                    )
                )

    for a, t in txs:
        if bucket and a > bucket[-1][0] * (1 + tolerance):
            flush()
            bucket = []
        bucket.append((a, t))
    flush()
    return out


def isolation_forest(g: GraphData, top_fraction: float = 0.005, seed: int = 0) -> list[Finding]:
    """Isolation Forest (Liu et al. 2008) over connectivity features of organisations/persons. Unsupervised: there is no notion of
    'planted' here, and the score is a relative rank, not a probability. Reported LOW severity; useful as a triage hint only."""
    import numpy as np
    from sklearn.ensemble import IsolationForest

    ids = [i for i, (t, _, _) in g.entities.items() if t in ("Person", "Company", "Organisation", "Supplier")]
    if len(ids) < 50:
        return []
    feats = []
    for i in ids:
        ed: list[Edge] = g.out.get(i, []) + g.inn.get(i, [])
        types = Counter(e.type for e in ed)
        nbrs = {e.dst if e.src == i else e.src for e in ed}
        feats.append(
            [
                len(ed),
                len(nbrs),
                len(types),
                len(g.out.get(i, [])),
                len(g.inn.get(i, [])),
                types.get("OWNS", 0),
                types.get("DIRECTS", 0),
                types.get("SUPPLIES", 0),
            ]
        )
    x = np.log1p(np.array(feats, dtype=float))
    model = IsolationForest(n_estimators=200, random_state=seed, contamination="auto").fit(x)
    score = -model.score_samples(x)  # higher = more anomalous
    k = max(1, int(len(ids) * top_fraction))
    order = np.argsort(-score)[:k]
    return [
        Finding(
            "isolation_forest",
            "LOW",
            f"{g.name(ids[j])} has an unusual combination of connectivity features (rank {r + 1} of {len(ids)} by isolation score {score[j]:.3f}). "
            "Unsupervised triage hint: no claim about why.",
            [ids[j]],
            [{"isolation_score": round(float(score[j]), 4), "rank": r + 1, "degree": feats[j][0]}],
            round(float(score[j]), 4),
            f"if:{ids[j]}",
        )
        for r, j in enumerate(order)
    ]


DETECTORS = {
    "ownership_cycle": ownership_cycles,
    "hub_director": hub_directors,
    "supplier_concentration": supplier_concentration,
    "relationship_burst": relationship_bursts,
    "transaction_round_trip": transaction_round_trips,
    "isolation_forest": isolation_forest,
}
__all__ = ["DETECTORS", "Finding", "modified_z", "math"]
