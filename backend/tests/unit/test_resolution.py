from __future__ import annotations

from atlas.resolution.engine import resolve_family
from atlas.resolution.records import to_rec


def test_events_are_not_resolved() -> None:
    assert to_rec("e1", "Event", "Meeting", {}) is None


def test_name_only_records_with_nothing_in_common_do_not_pair() -> None:
    recs = [
        to_rec(f"P{i}", "Person", n, {})
        for i, n in enumerate(["Anna Kowalski", "Brian Okafor", "Chen Wei", "Dmitri Sokolov"])
    ]
    res = resolve_family([r for r in recs if r], "person", seed=0)
    assert all(s.posterior < 0.5 for s in res.scored)


def test_identifier_disagreement_is_capped_in_em() -> None:
    """Regression: at full scale EM drifted to a class where registration ids disagreed 73% of the time among 'matches'."""
    from collections import Counter

    from atlas.resolution.fs import fit

    specs = [("name", ("diff", "close", "same")), ("registration_id", ("diff", "typo", "same"))]
    # Candidate pairs: many share a name but have different ids (homonyms); few share both.
    blocked: Counter = Counter({(2, 0): 400, (1, 0): 300, (2, 2): 40, (0, 0): 200})  # type: ignore[type-arg]
    rand: Counter = Counter({(0, 0): 900, (1, 0): 90, (2, 0): 10})  # type: ignore[type-arg]
    free = fit("org", specs, blocked, rand)
    capped = fit("org", specs, blocked, rand, m_disagree_caps={"registration_id": 0.05})
    assert capped.fields[1].m[0] <= 0.05 + 1e-9
    assert capped.fields[1].weight(0) < free.fields[1].weight(0) or free.fields[1].m[0] <= 0.05
    assert abs(sum(capped.fields[1].m) - 1) < 1e-9
