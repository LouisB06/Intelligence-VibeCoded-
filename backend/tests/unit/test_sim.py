from __future__ import annotations

import copy

import pytest

from atlas.sim import engine

# a -> c, b -> c (c needs 1 of 2), c -> d (sink); e -> f (needs its single supplier)
NET = {
    "nodes": [
        {"id": "a", "p_fail": 0.1, "recovery_days": 5},
        {"id": "b", "p_fail": 0.1, "recovery_days": 5},
        {"id": "c", "p_fail": 0.0, "recovery_days": 5, "needs": 1},
        {"id": "d", "p_fail": 0.0, "recovery_days": 5},
        {"id": "e", "p_fail": 0.05, "recovery_days": 10},
        {"id": "f", "p_fail": 0.0, "recovery_days": 5},
    ],
    "edges": [["a", "c"], ["b", "c"], ["c", "d"], ["e", "f"]],
}


def test_validation_rejects_bad_networks() -> None:
    cyc = copy.deepcopy(NET)
    cyc["edges"].append(["d", "a"])
    for bad, why in (
        (cyc, "cycle"),
        ({"nodes": [], "edges": []}, "1.."),
        ({"nodes": [{"id": "x"}, {"id": "x"}], "edges": []}, "duplicate"),
        ({"nodes": [{"id": "x", "p_fail": 2}], "edges": []}, "p_fail"),
        ({"nodes": [{"id": "x"}], "edges": [["x", "y"]]}, "bad edge"),
        ({"nodes": [{"id": "x", "needs": 2}], "edges": []}, "needs"),
    ):
        with pytest.raises(engine.NetworkError, match=why):
            engine.validate(bad)


def test_reproducible_and_seed_sensitive() -> None:
    a = engine.run(NET, [], 7, 1000)
    assert a == engine.run(NET, [], 7, 1000)
    assert a != engine.run(NET, [], 8, 1000)
    assert engine.params_hash(NET, [], 7, 1000) != engine.params_hash(NET, [], 7, 2000)


def test_no_disruption_means_zero_delta_and_always_flagged_simulated() -> None:
    r = engine.run(NET, [], 1, 1000)
    assert r["delivery_fraction"]["delta_mean"] == 0.0 and r["simulated"] is True and "Not a prediction" in r["banner"]


def test_monte_carlo_matches_analytic_probability() -> None:
    # sink d is down iff c down; c down iff both a and b down (needs 1 of 2): p = 0.1*0.1 = 0.01. sink f down iff e down: 0.05.
    r = engine.run(NET, [], 3, 20000, sensitivity=False)
    by = {n["id"]: n for n in r["node_unavailability"]}
    assert by["d"]["unavailable"] == pytest.approx(0.01, abs=0.004)
    assert by["f"]["unavailable"] == pytest.approx(0.05, abs=0.007)
    lo, hi = by["f"]["unavailable_ci95"]
    assert lo < 0.05 < hi
    assert r["delivery_fraction"]["baseline_mean"] == pytest.approx(1 - (0.01 + 0.05) / 2, abs=0.006)


def test_disruption_hurts_and_redundancy_absorbs_single_loss() -> None:
    kill_e = engine.run(NET, [{"node_id": "e", "p_fail": 1.0}], 3, 4000, sensitivity=False)
    assert kill_e["delivery_fraction"]["delta_mean"] == pytest.approx(
        -0.475, abs=0.01
    )  # f lost for sure: one of two sinks, minus its 5 % baseline
    assert kill_e["delivery_fraction"]["delta_ci95"][1] < -0.4
    kill_a = engine.run(
        NET, [{"node_id": "a", "p_fail": 1.0}], 3, 4000, sensitivity=False
    )  # b still feeds c, so loss is only b's failure
    # d is down iff b fails (0.1) instead of both fail (0.01): sink d loses 0.09; averaged over 2 sinks = -0.045
    assert kill_a["delivery_fraction"]["delta_mean"] == pytest.approx(-0.045, abs=0.01)
    with pytest.raises(engine.NetworkError):
        engine.run(NET, [{"node_id": "zzz"}], 0, 1000)


def test_single_points_of_failure_and_sensitivity_ranking() -> None:
    r = engine.run(NET, [], 5, 3000)
    spof = {s["id"]: s["sinks_lost"] for s in r["single_points_of_failure"]}
    assert spof == {"c": 1, "d": 1, "e": 1, "f": 1}  # a and b are redundant, so neither is a single point of failure
    assert r["sensitivity_one_at_a_time"][0]["id"] == "e"  # most damaging to double: the non-redundant supplier


def test_restoration_times_reflect_recovery_rates() -> None:
    slow = copy.deepcopy(NET)
    slow["nodes"][4]["recovery_days"] = 100.0
    fast = engine.run(NET, [{"node_id": "e"}], 9, 1000, sensitivity=False)["restoration_days"]["median_given_down"]
    assert (
        engine.run(slow, [{"node_id": "e"}], 9, 1000, sensitivity=False)["restoration_days"]["median_given_down"]
        > 5 * fast
    )
    assert (
        engine.run(NET, [], 9, 1000, sensitivity=False)["restoration_days"]["share_with_any_sink_down_at_start"] < 0.2
    )


def test_generator_is_deterministic_valid_and_labelled() -> None:
    g1, g2 = engine.generate(4), engine.generate(4)
    assert g1 == g2 != engine.generate(5) and g1["origin"] == "SIMULATED"
    engine.validate(g1)
    with pytest.raises(engine.NetworkError):
        engine.generate(0, [3])
