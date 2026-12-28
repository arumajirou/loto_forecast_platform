"""T-5202 (issue 500): detection-rate report with Wilson interval per model, rule, strength."""

from __future__ import annotations

import pytest
from loto.evaluation.planted_power import detection_report, power_verdict

Z = 1.96  # two-sided 95% normal quantile, fixed by the card (theory)


def wilson(k: int, n: int) -> tuple[float, float]:
    """Wilson score interval from the standard formula."""
    p = k / n
    denom = 1.0 + Z * Z / n
    center = (p + Z * Z / (2 * n)) / denom
    half = Z * ((p * (1 - p)) / n + Z * Z / (4 * n * n)) ** 0.5 / denom
    return center - half, center + half


def outcomes() -> dict[tuple[str, str, int], list[bool]]:
    """Fixed hand-built detection outcomes: seer sees the lag rule, blind never does."""
    blind = [False] * 10
    return {
        ("seer", "lag", 0): [False] * 100,
        ("seer", "lag", 1): [True] * 4 + [False] * 6,
        ("seer", "lag", 2): [True] * 6 + [False] * 4,
        ("seer", "cycle", 0): list(blind),
        ("blind", "lag", 0): list(blind),
        ("blind", "lag", 1): list(blind),
        ("blind", "lag", 2): list(blind),
    }


def test_strength_zero_row_is_always_reported() -> None:
    rows = detection_report(outcomes())
    keys = [(r["model"], r["rule"], r["strength"]) for r in rows]
    assert keys == sorted(outcomes())  # one row per input key, strength 0 never dropped
    zero = next(
        r for r in rows if r["model"] == "seer" and r["rule"] == "lag" and r["strength"] == 0
    )
    assert zero["rate"] == 0.0
    low, high = wilson(0, 100)
    assert zero["wilson_low"] == pytest.approx(low)
    assert zero["wilson_high"] == pytest.approx(high)
    assert high <= 0.05  # zero false detections in 100 is consistent with alpha = 0.05


def test_detection_grows_with_strength_for_seer() -> None:
    rows = [r for r in detection_report(outcomes()) if r["model"] == "seer" and r["rule"] == "lag"]
    rates = [r["rate"] for r in rows]  # strengths 0, 1, 2 in sorted order
    assert rates == [0.0, 0.4, 0.6]  # 0/10, 4/10, 6/10 by hand
    assert rates[0] < rates[1] < rates[2]
    low, high = wilson(6, 10)
    top = rows[2]
    assert top["wilson_low"] == pytest.approx(low)
    assert top["wilson_high"] == pytest.approx(high)


def test_no_detection_is_no_demonstrated_power() -> None:
    assert power_verdict(0) == "NO_DEMONSTRATED_POWER"
    assert power_verdict(1) == "HAS_POWER"
    rows = [r for r in detection_report(outcomes()) if r["model"] == "blind"]
    assert len(rows) == 3
    assert all(r["rate"] == 0.0 for r in rows)
    assert power_verdict(sum(int(r["rate"] * 10) for r in rows)) == "NO_DEMONSTRATED_POWER"
