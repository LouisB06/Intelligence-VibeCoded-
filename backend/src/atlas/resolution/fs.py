"""Fellegi–Sunter probabilistic record linkage.

For each field f and agreement level l we need two probabilities:
    m[f][l] = P(level l | records are the same entity)      u[f][l] = P(level l | different entities)
The match weight of a pair is  W = Σ_f log2(m[f][l_f] / u[f][l_f])  over fields where both values exist, and
    posterior = 1 / (1 + 2^-(W + log2(prior/(1-prior)))).
Estimation (no labels needed): expectation-maximisation on the blocked candidate pairs, estimating m, u and the
prior together. u is *initialised* from uniformly random pairs (almost all non-matches) but is then re-estimated:
candidate non-matches are much more alike than random pairs (that is why blocking selected them), so holding u fixed
at the random-pair value makes EM label nearly every candidate a match (observed in practice — see tests).
Constraint: for strong identifier fields (registration / national id) the disagree level's m is capped (default 5% in
engine.py): a true match with both identifiers present almost always agrees on them, but unconstrained EM can drift to a
latent class that is not "same entity" (observed at full scale: orgs sharing a name token, country and city were labelled
matches although their registration ids differed). The cap is an explicit modelling assumption, not fitted.
Assumes conditional independence of fields given match status; correlated fields (e.g. phone & address) make the
posterior over-confident. `calibration` in engine.py measures this against labelled data.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass, field

Pattern = tuple[int | None, ...]


@dataclass
class FieldParams:
    name: str
    labels: tuple[str, ...]
    m: list[float]
    u: list[float]

    def weight(self, level: int) -> float:
        return float(math.log2(self.m[level] / self.u[level]))


@dataclass
class FSModel:
    family: str
    fields: list[FieldParams]
    prior: float
    em_iterations: int = 0
    log_likelihood: float = 0.0
    n_blocked: int = 0
    n_random: int = 0
    diagnostics: list[str] = field(default_factory=list)

    @property
    def prior_log2_odds(self) -> float:
        return math.log2(self.prior / (1 - self.prior))

    def total_weight(self, pattern: Pattern) -> float:
        return sum(f.weight(lv) for f, lv in zip(self.fields, pattern, strict=True) if lv is not None)

    def posterior_from_weight(self, w: float) -> float:
        x = max(-60.0, min(60.0, w + self.prior_log2_odds))
        return float(1.0 / (1.0 + 2.0**-x))

    def posterior(self, pattern: Pattern) -> float:
        return self.posterior_from_weight(self.total_weight(pattern))

    def to_dict(self) -> dict[str, object]:
        return {
            "family": self.family,
            "prior": self.prior,
            "em_iterations": self.em_iterations,
            "log_likelihood": self.log_likelihood,
            "n_blocked_pairs": self.n_blocked,
            "n_random_pairs": self.n_random,
            "diagnostics": self.diagnostics,
            "fields": [
                {
                    "name": f.name,
                    "labels": list(f.labels),
                    "m": [round(x, 6) for x in f.m],
                    "u": [round(x, 6) for x in f.u],
                    "weights_log2": [round(f.weight(i), 3) for i in range(len(f.labels))],
                }
                for f in self.fields
            ],
        }

    @property
    def version(self) -> str:
        blob = json.dumps(
            {
                "p": round(self.prior, 6),
                "f": [(f.name, [round(x, 5) for x in f.m], [round(x, 5) for x in f.u]) for f in self.fields],
            }
        )
        return f"fs-{self.family}-{hashlib.sha256(blob.encode()).hexdigest()[:10]}"


def estimate_u(
    specs: list[tuple[str, tuple[str, ...]]], random_patterns: Counter[Pattern], alpha: float = 0.5
) -> list[list[float]]:
    out: list[list[float]] = []
    for fi, (_, labels) in enumerate(specs):
        k = len(labels)
        counts = [0.0] * k
        for pat, c in random_patterns.items():
            if pat[fi] is not None:
                counts[pat[fi]] += c  # type: ignore[index]
        total = sum(counts) + alpha * k
        out.append([(c + alpha) / total for c in counts])
    return out


def fit(
    family: str,
    specs: list[tuple[str, tuple[str, ...]]],
    blocked: Counter[Pattern],
    random: Counter[Pattern],
    *,
    max_iter: int = 200,
    tol: float = 1e-9,
    init_prior: float = 0.05,
    m_disagree_caps: dict[str, float] | None = None,
) -> FSModel:
    caps = m_disagree_caps or {}
    u_random = estimate_u(specs, random)
    u_blocked = estimate_u(specs, blocked)  # marginal over *all* candidates (matches and non-matches mixed)
    # Start between the two: random pairs alone are too extreme for fields that drive blocking (e.g. identical event titles),
    # which makes EM start — and stay — in the "everything matches" local optimum.
    u = [[(a + b) / 2 for a, b in zip(ur, ub, strict=True)] for ur, ub in zip(u_random, u_blocked, strict=True)]
    k = [len(lb) for _, lb in specs]
    # initial m: monotone increasing in agreement level
    m: list[list[float]] = [[float((lv + 1) ** 3) for lv in range(kk)] for kk in k]
    m = [[x / sum(row) for x in row] for row in m]
    p = init_prior
    n_total = sum(blocked.values())
    diag: list[str] = []
    ll_prev = -math.inf
    it = 0
    pats = list(blocked.items())
    for it in range(1, max_iter + 1):  # noqa: B007  (read after the loop)
        lw = [[math.log2(m[f][lv] / u[f][lv]) for lv in range(k[f])] for f in range(len(k))]
        base = math.log2(p / (1 - p))
        g_sum = 0.0
        num_m = [[0.01] * kk for kk in k]
        den_m = [0.01 * kk for kk in k]
        num_u = [[0.01] * kk for kk in k]
        den_u = [0.01 * kk for kk in k]
        ll = 0.0
        for pat, c in pats:
            lo = base + sum(lw[f][lv] for f, lv in enumerate(pat) if lv is not None)
            lo = max(-60.0, min(60.0, lo))
            g = 1.0 / (1.0 + 2.0**-lo)
            # log-likelihood contribution (natural log) of this pattern under the mixture
            lm = math.log(p) + sum(math.log(m[f][lv]) for f, lv in enumerate(pat) if lv is not None)
            lu = math.log(1 - p) + sum(math.log(u[f][lv]) for f, lv in enumerate(pat) if lv is not None)
            mx = max(lm, lu)
            ll += c * (mx + math.log(math.exp(lm - mx) + math.exp(lu - mx)))
            g_sum += c * g
            for f, lv in enumerate(pat):
                if lv is not None:
                    num_m[f][lv] += c * g
                    den_m[f] += c * g
                    num_u[f][lv] += c * (1 - g)
                    den_u[f] += c * (1 - g)
        p = min(max(g_sum / n_total, 1e-6), 1 - 1e-6) if n_total else init_prior
        m = [[x / den_m[f] for x in num_m[f]] for f in range(len(k))]
        u = [[x / den_u[f] for x in num_u[f]] for f in range(len(k))]
        for f, (fname, _) in enumerate(
            specs
        ):  # constrained M-step: strong identifiers rarely disagree among true matches
            cap = caps.get(fname)
            if cap is not None and m[f][0] > cap:
                rest = sum(m[f][1:])
                m[f] = [cap] + [x * (1 - cap) / rest for x in m[f][1:]] if rest > 0 else m[f]
        converged = abs(ll - ll_prev) < tol * max(1.0, abs(ll))
        ll_prev = ll
        if converged:
            break
    if p > 0.5:
        diag.append(
            f"estimated match prior {p:.3f} > 0.5 within candidate pairs: blocking may be too tight or the classes may have swapped"
        )
    if p < 1e-3:
        diag.append(
            f"estimated match prior {p:.5f} is very low: few true matches present, weights are poorly determined"
        )
    for f in range(len(k)):  # sanity: top level should favour matches
        if m[f][-1] < u[f][-1]:
            diag.append(
                f"field {specs[f][0]!r}: top agreement level is more common among non-matches than matches (check model)"
            )
    fields = [FieldParams(specs[f][0], specs[f][1], m[f], u[f]) for f in range(len(k))]
    return FSModel(
        family,
        fields,
        p,
        em_iterations=it,
        log_likelihood=ll_prev if it else 0.0,
        n_blocked=n_total,
        n_random=sum(random.values()),
        diagnostics=diag,
    )
