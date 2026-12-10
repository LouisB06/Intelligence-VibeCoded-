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
