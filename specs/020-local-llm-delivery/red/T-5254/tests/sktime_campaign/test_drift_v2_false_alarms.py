"""T-5254 (issue 505): v2 drift thresholds allow for chance on fair draws."""

from __future__ import annotations

import numpy as np
import pytest

from loto.sktime_campaign.prospective import DriftPolicyV2, v2_drift_level

N_SEEDS = 1000
N_DRAWS = 50
ALARM_LIMIT = 80  # 8 % of 1000 seeds
N3_FORECAST = 4.0
N3_REF_HIT = 0.3  # P(|X - 4| <= 1) = 3/10 per cell
N3_REF_MAE = 2.5  # E|X - 4| = 25/10 per cell
MINI_FORECAST = np.array([2.0, 8.0, 16.0, 24.0, 30.0])
MINI_REF_HIT = 3.0 / 37.0  # P(|X - f| <= 1) = 3/37 per position
MINI_REF_MAE = 455.0 / 37.0  # mean of (631, 463, 351, 367, 463) / 37 / 5


def test_drift_policy_v2_has_alpha_default_005() -> None:
    assert DriftPolicyV2(game="numbers3").alpha == pytest.approx(0.05)
    assert DriftPolicyV2(game="numbers3", alpha=0.01).alpha == pytest.approx(0.01)


def test_numbers3_fair_draws_alarm_at_most_eight_percent() -> None:
    policy = DriftPolicyV2(game="numbers3")
    alarms = 0
    for seed in range(N_SEEDS):
        draws = np.random.default_rng(seed).integers(0, 10, size=(N_DRAWS, 3))
        gap = np.abs(draws - N3_FORECAST)
        level = v2_drift_level(
            (gap <= 1.0).mean(axis=1).tolist(),
            gap.mean(axis=1).tolist(),
            N3_REF_HIT,
            N3_REF_MAE,
            policy,
        )
        if level in {"CRITICAL", "SUSPICIOUS_ABOVE_CEILING"}:
            alarms += 1
    assert alarms <= ALARM_LIMIT


def test_mini_fair_draws_alarm_at_most_eight_percent() -> None:
    policy = DriftPolicyV2(game="mini")
    alarms = 0
    for seed in range(N_SEEDS):
        draws = np.random.default_rng(seed).integers(1, 38, size=(N_DRAWS, 5))
        gap = np.abs(draws - MINI_FORECAST)
        level = v2_drift_level(
            (gap <= 1.0).mean(axis=1).tolist(),
            gap.mean(axis=1).tolist(),
            MINI_REF_HIT,
            MINI_REF_MAE,
            policy,
        )
        if level in {"CRITICAL", "SUSPICIOUS_ABOVE_CEILING"}:
            alarms += 1
    assert alarms <= ALARM_LIMIT


def test_extreme_hit_rates_still_alarm_with_enough_draws() -> None:
    policy = DriftPolicyV2(game="numbers3")
    # 60 draws at 1/3 and 140 at 0: mean = 20/200 = 0.10, far below the ceiling.
    low = v2_drift_level(
        [1.0 / 3.0] * 60 + [0.0] * 140,
        [N3_REF_MAE] * 200,
        N3_REF_HIT,
        N3_REF_MAE,
        policy,
    )
    # 120 draws at 1.0 and 80 at 0: mean = 120/200 = 0.60, far above the ceiling.
    high = v2_drift_level(
        [1.0] * 120 + [0.0] * 80,
        [N3_REF_MAE] * 200,
        N3_REF_HIT,
        N3_REF_MAE,
        policy,
    )
    assert low == "CRITICAL"
    assert high == "SUSPICIOUS_ABOVE_CEILING"


def test_fewer_than_twenty_draws_is_insufficient_data() -> None:
    policy = DriftPolicyV2(game="numbers3")
    low = v2_drift_level([0.0] * 19, [N3_REF_MAE] * 19, N3_REF_HIT, N3_REF_MAE, policy)
    high = v2_drift_level([1.0] * 19, [N3_REF_MAE] * 19, N3_REF_HIT, N3_REF_MAE, policy)
    assert low == "INSUFFICIENT_DATA"
    assert high == "INSUFFICIENT_DATA"
    # 20 draws is enough: 12 ones and 8 zeros give mean 0.60 > ceiling + allowance.
    boundary = v2_drift_level(
        [1.0] * 12 + [0.0] * 8,
        [N3_REF_MAE] * 20,
        N3_REF_HIT,
        N3_REF_MAE,
        policy,
    )
    assert boundary == "SUSPICIOUS_ABOVE_CEILING"
