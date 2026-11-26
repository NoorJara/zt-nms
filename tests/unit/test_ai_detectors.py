"""Isolation forest, seasonal profile and their consensus: deterministic and explainable."""

from __future__ import annotations

import math

from ztnms.modules.ai import evidence as ev

STEADY = [50.0 + 0.5 * math.sin(i) for i in range(40)]


def test_isolation_score_separates_an_outlier_and_is_repeatable() -> None:
    normal = ev.isolation_score(50.1, STEADY)
    outlier = ev.isolation_score(95.0, STEADY)
    assert normal is not None
    assert outlier is not None
    assert outlier > ev.IFOREST_THRESHOLD > normal
    assert ev.isolation_score(95.0, STEADY) == outlier  # same inputs, same score


def test_isolation_needs_enough_finite_data() -> None:
    assert ev.isolation_score(1.0, [1.0] * 5) is None
    assert ev.isolation_score(float("nan"), STEADY) is None
    assert ev.isolation_score(5.0, [3.0] * 30) is not None  # constant baseline does not crash


def daily(peak_hour: int = 14) -> list[tuple[int, float]]:
    """Seven days of a cycle: ~80 at the peak hour, ~20 at any other."""
    return [
        (h, (80.0 if h == peak_hour else 20.0) + (d % 3) * 0.5) for d in range(7) for h in range(24)
    ]


def test_seasonal_profile_knows_what_is_usual_at_each_hour() -> None:
    hist = daily()
    assert ev.seasonal_detect(80.5, 14, hist).state == "normal"  # high, but usual at 14 h
    assert ev.seasonal_detect(80.5, 3, hist).state == "departure"  # the same value at 3 h is not
    assert ev.seasonal_detect(20.2, 3, hist).state == "normal"


def test_seasonal_needs_history_for_that_hour() -> None:
    assert ev.seasonal_detect(1.0, 5, [(5, 1.0)] * 2).state == "insufficient"
    assert ev.seasonal_detect(None, 5, daily()).state == "insufficient"


def test_ensemble_consensus() -> None:
    hist = daily()
    base = [20.0 + 0.4 * math.sin(i) for i in range(40)]
    spike = ev.ensemble(90.0, base, 3, hist)
    assert spike["consensus"] == "departure"
    assert {m["name"] for m in spike["methods"]} == {  # type: ignore[attr-defined]
        "z-score",
        "isolation-forest",
        "seasonal",
    }
    calm = ev.ensemble(20.1, base, 3, hist)
    assert calm["consensus"] == "normal"
    nothing = ev.ensemble(None, [], 3, [])
    assert nothing["consensus"] == "insufficient"
