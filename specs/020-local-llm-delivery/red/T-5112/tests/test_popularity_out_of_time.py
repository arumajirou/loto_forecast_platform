"""T-5112 (issue 491): recommend only when the count model beats the mean model out of time."""

from __future__ import annotations

import numpy as np

from loto.game.geometry import geometry_for
from loto.strategy.popularity_distribution import out_of_time_recommendation

GEOMETRY = geometry_for("mini")
UNIVERSE = np.arange(GEOMETRY.value_min, GEOMETRY.value_max + 1)
BASE_RATE = 4.5e-4  # ~400 expected co-winners at median sales


def _unique_combos(rng: np.random.Generator, n: int) -> list[list[int]]:
    combos: list[list[int]] = []
    while len(combos) < n:
        values = sorted(rng.choice(UNIVERSE, size=GEOMETRY.positions, replace=False).tolist())
        if values not in combos:
            combos.append(values)
    return combos


def _sales(rng: np.random.Generator, n: int) -> np.ndarray:
    return rng.integers(800_000, 1_200_000, size=n).astype(float)


def test_unbiased_synthetic_data_recommends_nothing() -> None:
    rng = np.random.default_rng(5112)
    combos = _unique_combos(rng, 50)
    sales = _sales(rng, 50)
    mu = sales * BASE_RATE  # popularity identical for every combination: no bias anywhere
    counts = rng.poisson(mu).tolist()

    result = out_of_time_recommendation(combos, counts, GEOMETRY, sales=sales, holdout=30)

    assert result["recommended_combinations"] == []
    assert result["beats_mean_model"] is False
    assert float(result["count_log_loss"]) >= float(result["mean_log_loss"])


def test_contains_seven_is_judged_on_the_same_unused_draws() -> None:
    rng = np.random.default_rng(5113)
    combos = _unique_combos(rng, 48)
    sales = _sales(rng, 48)
    has_seven = np.array([1.0 if 7 in combo else 0.0 for combo in combos])
    mu = sales * BASE_RATE
    mu[:24] *= np.where(has_seven[:24] > 0.0, 2.0, 1.0)  # used draws: 7 looks popular
    mu[24:] *= np.where(has_seven[24:] > 0.0, 0.5, 1.0)  # unused draws: 7 is not
    counts = rng.poisson(mu).tolist()

    result = out_of_time_recommendation(combos, counts, GEOMETRY, sales=sales, holdout=24)

    assert result["contains_seven_feature"] is False
