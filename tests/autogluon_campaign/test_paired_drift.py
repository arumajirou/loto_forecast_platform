"""T-5253 (issue 505): drift is judged on the paired difference to the baseline."""

from __future__ import annotations

import numpy as np

from loto.autogluon_campaign.holdout_prospective_score import paired_drift_state

DRAWS = 20  # PaceConfig.min_draws
REPEATS = 400
CRITICAL_BOUND = 30  # alpha * REPEATS = 20 at alpha = 0.05, plus sampling margin


def _fair_pair(seed: int) -> tuple[list[int], list[int]]:
    """Two independent fair-hit sequences for the same draws (no degradation)."""
    rng = np.random.default_rng(seed)
    champion = rng.integers(0, 2, size=DRAWS).tolist()
    candidate = rng.integers(0, 2, size=DRAWS).tolist()
    return candidate, champion


def test_unchanged_constant_is_critical_at_most_at_alpha() -> None:
    critical = 0
    for rep in range(REPEATS):
        candidate, champion = _fair_pair(5000 + rep)
        state = paired_drift_state(candidate, champion)
        assert state in {"INSUFFICIENT_DATA", "STABLE", "CRITICAL"}
        critical += state == "CRITICAL"
    assert critical <= CRITICAL_BOUND


def test_real_degradation_is_detected() -> None:
    # champion hits every draw, candidate misses every one: log_e after 20
    # updates is about 10.9 >= ln(1/0.05) = 3.0, so the gate must accept.
    champion = [1] * DRAWS
    candidate = [0] * DRAWS
    assert paired_drift_state(candidate, champion) == "CRITICAL"


def test_few_draws_give_insufficient_data() -> None:
    # below min_draws the status is undecided, even under total degradation
    assert paired_drift_state([0] * 5, [1] * 5) == "INSUFFICIENT_DATA"
    # exactly at min_draws with no difference: log_e = 0 < ln(20), so STABLE
    assert paired_drift_state([1] * DRAWS, [1] * DRAWS) == "STABLE"
