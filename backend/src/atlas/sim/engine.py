"""Supply-network disruption simulation on SYNTHETIC / hypothetical networks. Never a prediction of real-world events.

Model. A node is *operational* iff it has not failed by itself AND (it has no suppliers OR at least `needs` of its suppliers are operational).
Own failure ~ Bernoulli(p_fail), independent across nodes (an assumption: no common-cause failures). A disruption raises a node's p_fail
(1.0 = forced failure). Delivery fraction = share of sink nodes (no customers) that are operational.

* Monte Carlo (vectorised, seeded): scenario vs baseline use COMMON RANDOM NUMBERS, so the paired difference has far lower variance.
* Discrete-event restoration: each failed node recovers after Exp(recovery_days); a heap of recovery events re-evaluates the network and records when each sink first works.
* Dependency analysis: each node failed alone → how many sinks are lost (single points of failure).
* Sensitivity: one-at-a-time, doubling each node's p_fail (common random numbers). Sobol indices are NOT implemented.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import math
from typing import Any

import numpy as np

BANNER = "SIMULATED — a hypothetical scenario on a synthetic network. Not a prediction of real-world events."
MAX_NODES, MAX_TRIALS = 200, 20_000


class NetworkError(ValueError):
    pass


def validate(net: dict[str, Any]) -> tuple[list[str], dict[str, list[str]]]:
    """Return (topological order, predecessors). Raises NetworkError."""
    nodes = net.get("nodes", [])
    if not 1 <= len(nodes) <= MAX_NODES:
        raise NetworkError(f"network needs 1..{MAX_NODES} nodes")
    ids = [n["id"] for n in nodes]
    if len(set(ids)) != len(ids):
        raise NetworkError("duplicate node ids")
    preds: dict[str, list[str]] = {i: [] for i in ids}
    for a, b in net.get("edges", []):
        if a not in preds or b not in preds or a == b:
            raise NetworkError(f"bad edge {a!r}->{b!r}")
        preds[b].append(a)
    for n in nodes:
        if not 0 <= float(n.get("p_fail", 0)) <= 1:
            raise NetworkError(f"p_fail of {n['id']} must be in [0,1]")
        if float(n.get("recovery_days", 1)) <= 0:
            raise NetworkError(f"recovery_days of {n['id']} must be > 0")
        if int(n.get("needs", 1)) > max(1, len(preds[n["id"]])) or int(n.get("needs", 1)) < 1:
            raise NetworkError(f"needs of {n['id']} must be between 1 and its number of suppliers")
    indeg = {i: len(p) for i, p in preds.items()}
    succ: dict[str, list[str]] = {i: [] for i in ids}
    for b, ps in preds.items():
        for a in ps:
            succ[a].append(b)
    order, stack = [], [i for i in ids if indeg[i] == 0]
    while stack:
        x = stack.pop()
        order.append(x)
        for y in succ[x]:
            indeg[y] -= 1
            if indeg[y] == 0:
                stack.append(y)
    if len(order) != len(ids):
        raise NetworkError("network contains a dependency cycle")
    return order, preds


def generate(seed: int, tiers: list[int] | None = None) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    tiers = tiers or [4, 6, 5, 3]
    if not 2 <= len(tiers) <= 8 or any(not 1 <= t <= 40 for t in tiers):
        raise NetworkError("tiers: 2..8 tiers of 1..40 nodes")
    nodes: list[dict[str, Any]] = []
    edges: list[list[str]] = []
    prev: list[str] = []
    for k, size in enumerate(tiers):
        cur = []
        for j in range(size):
            nid = f"T{k}N{j}"
            sup = []
            if prev:
                sup = list(rng.choice(prev, size=int(rng.integers(1, min(3, len(prev)) + 1)), replace=False))
                edges += [[s, nid] for s in sup]
            nodes.append(
                {
                    "id": nid,
                    "name": f"Synthetic tier-{k} node {j}",
                    "tier": k,
                    "p_fail": round(float(rng.uniform(0.02, 0.12)), 3),
                    "recovery_days": round(float(rng.uniform(3, 30)), 1),
                    "needs": 2 if len(sup) >= 3 and rng.random() < 0.3 else 1,
                }
            )
            cur.append(nid)
        prev = cur
    return {"nodes": nodes, "edges": edges, "origin": "SIMULATED"}


def params_hash(net: dict[str, Any], disruptions: list[dict[str, Any]], seed: int, trials: int) -> str:
    blob = json.dumps({"n": net, "d": disruptions, "s": seed, "t": trials}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


class _Net:
    def __init__(self, net: dict[str, Any]) -> None:
        self.order, preds = validate(net)
        self.ids = [n["id"] for n in net["nodes"]]
        self.ix = {i: k for k, i in enumerate(self.ids)}
        by = {n["id"]: n for n in net["nodes"]}
        self.name = [by[i].get("name", i) for i in self.ids]
        self.p = np.array([float(by[i].get("p_fail", 0)) for i in self.ids])
        self.rec = np.array([float(by[i].get("recovery_days", 1)) for i in self.ids])
        self.needs = [int(by[i].get("needs", 1)) for i in self.ids]
        self.preds = [[self.ix[a] for a in preds[i]] for i in self.ids]
        has_out = {a for ps in preds.values() for a in ps}
        self.sinks = [self.ix[i] for i in self.ids if i not in has_out]
        self.topo = [self.ix[i] for i in self.order]

    def operational(self, failed: np.ndarray) -> np.ndarray:
        """failed: (T, n) own-failure matrix → (T, n) operational matrix."""
        ok = np.zeros_like(failed, dtype=bool)
        for i in self.topo:
            own = ~failed[:, i]
            if self.preds[i]:
                own = own & (ok[:, self.preds[i]].sum(axis=1) >= self.needs[i])
            ok[:, i] = own
        return ok

    def operational_1(self, failed: list[bool]) -> list[bool]:
        ok = [False] * len(self.ids)
        for i in self.topo:
            good = not failed[i]
            if good and self.preds[i]:
                good = sum(ok[p] for p in self.preds[i]) >= self.needs[i]
            ok[i] = good
        return ok


def _wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    z, ph = 1.96, k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return round(c - h, 4), round(c + h, 4)


def run(
    net: dict[str, Any], disruptions: list[dict[str, Any]], seed: int, trials: int = 5000, sensitivity: bool = True
) -> dict[str, Any]:
    if not 100 <= trials <= MAX_TRIALS:
        raise NetworkError(f"trials must be 100..{MAX_TRIALS}")
    n = _Net(net)
    p_s = n.p.copy()
    for d in disruptions:
        if d["node_id"] not in n.ix:
            raise NetworkError(f"disruption targets unknown node {d['node_id']!r}")
        k = n.ix[d["node_id"]]
        p_s[k] = max(p_s[k], float(d.get("p_fail", 1.0)))
    rng = np.random.default_rng(seed)
    u = rng.random((trials, len(n.ids)))
    base_ok, scen_ok = n.operational(u < n.p), n.operational(u < p_s)  # common random numbers
    sinks = n.sinks
    base_f, scen_f = base_ok[:, sinks].mean(axis=1), scen_ok[:, sinks].mean(axis=1)
    diff = scen_f - base_f
    se = float(diff.std(ddof=1) / math.sqrt(trials))
    nodes = []
    for k, i in enumerate(n.ids):
        down_s, down_b = int((~scen_ok[:, k]).sum()), int((~base_ok[:, k]).sum())
        nodes.append(
            {
                "id": i,
                "name": n.name[k],
                "unavailable": round(down_s / trials, 4),
                "unavailable_ci95": _wilson(down_s, trials),
                "baseline_unavailable": round(down_b / trials, 4),
                "is_sink": k in sinks,
            }
        )

    # discrete-event restoration (smaller sample; same failure draws, independent recovery times)
    t_de, rr = min(trials, 500), np.random.default_rng(seed + 1)
    restore_all, ever_down = [], 0
    for t in range(t_de):
        failed = [bool(x) for x in (u[t] < p_s)]
        events = [(float(rr.exponential(n.rec[k])), k) for k in range(len(n.ids)) if failed[k]]
        heapq.heapify(events)
        state = n.operational_1(failed)
        first_ok = {s: (0.0 if state[s] else None) for s in sinks}
        if any(v is None for v in first_ok.values()):
            ever_down += 1
        while events and any(v is None for v in first_ok.values()):
            now, k = heapq.heappop(events)
            failed[k] = False
            state = n.operational_1(failed)
            for s in sinks:
                if first_ok[s] is None and state[s]:
                    first_ok[s] = now
        restore_all.append(max((v for v in first_ok.values() if v is not None), default=0.0))
    arr = np.array(restore_all)
    down = arr[arr > 0]

    spof = []
    for k, i in enumerate(n.ids):
        f = np.zeros((1, len(n.ids)), dtype=bool)
        f[0, k] = True
        lost = len(sinks) - int(n.operational(f)[0, sinks].sum())
        spof.append({"id": i, "name": n.name[k], "sinks_lost": lost, "of_sinks": len(sinks)})
    spof = sorted((s for s in spof if s["sinks_lost"] > 0), key=lambda s: (-s["sinks_lost"], s["id"]))[:10]

    sens: list[dict[str, Any]] = []
    if sensitivity:
        ts = min(trials, 2000)
        ref = n.operational(u[:ts] < p_s)[:, sinks].mean()
        for k, i in enumerate(n.ids):
            p2 = p_s.copy()
            p2[k] = min(1.0, max(2 * p2[k], p2[k] + 0.01))
            if p2[k] == p_s[k]:
                continue
            sens.append(
                {
                    "id": i,
                    "name": n.name[k],
                    "p_fail_from": round(float(p_s[k]), 4),
                    "p_fail_to": round(float(p2[k]), 4),
                    "delivery_change": round(float(n.operational(u[:ts] < p2)[:, sinks].mean() - ref), 5),
                }
            )
        sens = sorted(sens, key=lambda s: s["delivery_change"])[:10]

    pct = np.percentile(scen_f, [5, 50, 95])
    return {
        "simulated": True,
        "banner": BANNER,
        "seed": seed,
        "trials": trials,
        "sinks": len(sinks),
        "nodes_total": len(n.ids),
        "disruptions": disruptions,
        "delivery_fraction": {
            "baseline_mean": round(float(base_f.mean()), 4),
            "scenario_mean": round(float(scen_f.mean()), 4),
            "delta_mean": round(float(diff.mean()), 4),
            "delta_ci95": [round(float(diff.mean() - 1.96 * se), 4), round(float(diff.mean() + 1.96 * se), 4)],
            "scenario_p5_p50_p95": [round(float(x), 4) for x in pct],
            "ci_method": "paired difference, common random numbers, normal approximation",
        },
        "node_unavailability": sorted(nodes, key=lambda x: -x["unavailable"]),
        "restoration_days": {
            "trials": t_de,
            "share_with_any_sink_down_at_start": round(ever_down / t_de, 4),
            "median_given_down": round(float(np.median(down)), 2) if down.size else 0.0,
            "p90_given_down": round(float(np.percentile(down, 90)), 2) if down.size else 0.0,
            "model": "independent Exp(recovery_days) per failed node, heap-driven re-evaluation",
        },
        "single_points_of_failure": spof,
        "sensitivity_one_at_a_time": sens,
        "assumptions": [
            "node failures are independent (no common-cause failures)",
            "p_fail and recovery_days are scenario inputs, not estimated from data",
            "a node needs `needs` operational suppliers; capacity and inventory buffers are not modelled",
            "results describe this hypothetical network only",
        ],
    }
