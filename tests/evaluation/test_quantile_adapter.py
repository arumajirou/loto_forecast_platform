"""T-5033 (issue 483 task 2): the quantile adapter scores fair, control and leaky models alike."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest
from loto.evaluation.quantile_adapter import QuantileModel, quantile_forecaster

from loto.evaluation.null_controls import ControlConfig, Forecast, run_controls
from loto.evaluation.null_series import time_shuffled, uniform_random
from loto.evaluation.raw_baselines import geometry_for_logical_game
from loto.evaluation.theory_general import theoretical_bounds

GAMES: tuple[tuple[str, str, float], ...] = (
    ("miniloto", "mini", 0.2941),
    ("loto6", "loto6", 0.2350),
    ("loto7", "loto7", 0.2923),
)
"""Logical id, geometry key, and the issue's expected Hit@±1 of the ±1-optimal numbers."""

LEVELS: tuple[float, ...] = tuple(i / 799 for i in range(1, 799))
"""Dense shared grid; exact order-statistic quantiles on it decode to the theoretical optimum."""


def fair_quantiles(game: str) -> np.ndarray:
    """Exact fair (P, Q) quantiles: order-statistic quantiles of the fair draw law per slot."""
    geometry = geometry_for_logical_game(game)
    n, k = geometry.universe_size, geometry.positions
    total = math.comb(n, k)
    rows: list[list[float]] = []
    for slot in range(1, k + 1):
        support = list(range(slot, n - k + slot + 1))
        cdf = np.cumsum(
            [math.comb(v - 1, slot - 1) * math.comb(n - v, k - slot) / total for v in support]
        )
        row: list[float] = []
        for q in LEVELS:
            index = min(int(np.searchsorted(cdf, q - 1e-12, side="left")), len(support) - 1)
            row.append(float(support[index]))
        rows.append(row)
    return np.asarray(rows, dtype=float)


def fair_model(game: str) -> QuantileModel:
    """A model returning the exact fair quantiles for every history, batched in one call."""
    quantiles = fair_quantiles(game)

    def model(histories: Sequence[pd.DataFrame]) -> np.ndarray:
        return np.stack([quantiles] * len(histories))

    return model


def make_rows(game: str, count: int = 30, seed: int = 0) -> pd.DataFrame:
    geometry = geometry_for_logical_game(game)
    rng = np.random.default_rng(seed)
    draws = np.stack(
        [
            np.sort(
                rng.choice(
                    np.arange(1, geometry.universe_size + 1),
                    size=geometry.positions,
                    replace=False,
                )
            )
            for _ in range(count)
        ]
    )
    frame: dict[str, object] = {
        "draw_no": np.arange(1, count + 1),
        "draw_date": [f"2020-01-{i + 1:02d}" for i in range(count)],
    }
    for j, name in enumerate(geometry.column_names()):
        frame[name] = draws[:, j]
    return pd.DataFrame(frame)


def expected_rate(game: str, points: np.ndarray) -> float:
    """Exact expected Hit@±1 of ``points`` under the fair law (enumerated, no sampling)."""
    geometry = geometry_for_logical_game(game)
    n, k = geometry.universe_size, geometry.positions
    total = math.comb(n, k)
    rate = 0.0
    for slot in range(1, k + 1):
        rate += sum(
            math.comb(v - 1, slot - 1) * math.comb(n - v, k - slot) / total
            for v in range(slot, n - k + slot + 1)
            if abs(v - points[slot - 1]) <= 1
        )
    return rate / k


def test_exact_fair_quantiles_reach_the_pm1_optimum() -> None:
    for game, key, target in GAMES:
        bounds = theoretical_bounds(key, tau=1)
        forecast = quantile_forecaster(fair_model(game), game, LEVELS)([make_rows(game)])
        assert isinstance(forecast, Forecast)
        np.testing.assert_array_equal(forecast.points, [list(bounds.tau_prediction)])
        rate = expected_rate(key, np.asarray(forecast.points[0]))
        assert rate == pytest.approx(bounds.within_tau_ceiling, abs=1e-5)
        assert round(rate, 4) == target


def test_shuffled_and_random_controls_use_the_same_path() -> None:
    rows = make_rows("miniloto")
    forecaster = quantile_forecaster(fair_model("miniloto"), "miniloto", LEVELS)
    frames: tuple[pd.DataFrame, ...] = (
        rows,
        time_shuffled(rows, 7),
        uniform_random(rows, "miniloto", 7),
    )
    expected = [list(theoretical_bounds("mini", tau=1).tau_prediction)]
    for frame in frames:
        forecast = forecaster([frame])
        assert isinstance(forecast, Forecast)
        np.testing.assert_array_equal(forecast.points, expected)
        assert forecast.pmf is not None
        assert forecast.pmf.shape == (1, 5, 31)
        np.testing.assert_allclose(forecast.pmf.sum(axis=2), 1.0, atol=1e-9)


def test_fake_model_seeing_future_history_is_caught() -> None:
    rows = make_rows("miniloto", count=12, seed=3)
    columns = geometry_for_logical_game("miniloto").column_names()
    fair = fair_quantiles("miniloto")

    def leaky(histories: Sequence[pd.DataFrame]) -> np.ndarray:
        quantiles = np.stack([fair] * len(histories))
        for index in range(len(histories) - 1):
            own = float(np.mean(histories[index][columns].to_numpy()))
            nxt = float(np.mean(histories[index + 1][columns].to_numpy()))
            quantiles[index] += nxt - own
        return quantiles

    config = ControlConfig(
        holdout_size=0,
        eval_draws=10,
        min_train=2,
        seeds=(1,),
        n_boot=50,
        known_leak_fraction=0.5,
    )
    with pytest.raises(ValueError, match="leak"):
        run_controls(
            {"miniloto": rows},
            lambda game: quantile_forecaster(leaky, game, LEVELS),
            "leaky-model",
            config,
        )
