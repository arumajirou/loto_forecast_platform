"""T-5111 (issue 491): baseline for popularity payout ratio uses uniform-ticket mean."""

from __future__ import annotations

import numpy as np
import pytest

from loto.game.geometry import geometry_for
from loto.strategy.popularity import (
    FEATURE_NAMES,
    combination_features,
    expected_value_ratio,
    fit_popularity,
    suggest_unpopular,
)

G = geometry_for("loto7")


def _dataset(
    n: int = 200,
    signal: bool = True,
    seed: int = 0,
) -> tuple[list[list[int]], list[float]]:
    rng = np.random.default_rng(seed)
    combos: list[list[int]] = []
    winners: list[float] = []
    for _ in range(n):
        c = sorted(rng.choice(np.arange(1, 38), size=7, replace=False).tolist())
        f = combination_features(c, G)
        base = 3.0 + (4.0 * f[FEATURE_NAMES.index("frac_calendar")] if signal else 0.0)
        winners.append(max(rng.poisson(np.exp(base * 0.4)), 0))
        combos.append(c)
    return combos, winners


def test_uniform_tickets_mean_ratio_is_one() -> None:
    """Case 1: mean relative_payout_multiplier over uniform tickets is ~1."""
    combos, winners = _dataset(signal=True, seed=1)
    model = fit_popularity(combos, winners, G, n_permutations=200, seed=42)
    rng = np.random.default_rng(123)
    uniform: list[list[int]] = []
    for _ in range(500):
        c = sorted(rng.choice(np.arange(1, 38), size=7, replace=False).tolist())
        uniform.append(c)
    ratios = [
        float(expected_value_ratio(c, model, G)["relative_payout_multiplier"]) for c in uniform
    ]
    mean_ratio = float(np.mean(ratios))
    assert mean_ratio == pytest.approx(1.0, abs=0.15)


def test_suggest_order_matches_score_order() -> None:
    """Case 2: suggest_unpopular order is unchanged by the baseline fix."""
    combos, winners = _dataset(signal=True, seed=4)
    model = fit_popularity(combos, winners, G, n_permutations=100, seed=42)
    picks = suggest_unpopular(
        model,
        G,
        n_suggestions=5,
        n_candidates=2000,
        seed=42,
    )
    scores = [float(p["predicted_log_cowinners"]) for p in picks]
    assert scores == sorted(scores)
    ratios = [float(p["relative_payout_multiplier"]) for p in picks]
    assert ratios == sorted(ratios, reverse=True)


def test_p_value_never_zero() -> None:
    """Case 3: permutation p-value uses (count+1)/(B+1) so it is never 0."""
    combos, winners = _dataset(signal=True, seed=1)
    B = 200
    model = fit_popularity(combos, winners, G, n_permutations=B, seed=42)
    assert model.permutation_p_value >= 1.0 / (B + 1)


def test_model_stores_baseline_metadata() -> None:
    """Case 4: baseline seed, sample size and value are stored in the model."""
    combos, winners = _dataset(signal=True, seed=1)
    model = fit_popularity(
        combos,
        winners,
        G,
        n_permutations=200,
        seed=42,
        baseline_seed=99,
        baseline_n_samples=1000,
    )
    d = model.to_dict()
    assert d["baseline_seed"] == 99
    assert d["baseline_n_samples"] == 1000
    assert d["baseline_value"] > 0
    assert np.isfinite(d["baseline_value"])
