"""T-5201 (issue 500): planted-rule draws are legal for six games, fair at strength 0,
seed-deterministic, and their returned Hit@+/-1 ceiling is reachable by an oracle."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from loto.evaluation.planted_series import RULES, PlantedSeries, planted_series

from loto.game.geometry import geometry_for, known_games

SEED = 20261228


def _values(history: pd.DataFrame, game: str) -> np.ndarray:
    return history[geometry_for(game).column_names()].to_numpy(dtype=int)


def test_every_draw_is_legal_for_six_games() -> None:
    # Case 1: every game and every rule yields only legal outcomes.
    for game in known_games():
        geom = geometry_for(game)
        for rule in RULES:
            result = planted_series(game, rule, 0.5, 40, SEED)
            assert isinstance(result, PlantedSeries)
            values = _values(result.history, game)
            assert values.shape == (40, geom.positions)
            for row in values.tolist():
                geom.validate_outcome(row)  # raises ValueError when the draw is illegal


def test_strength_zero_is_fair_and_seed_is_deterministic() -> None:
    # Case 2a: strength 0 is a fair (uniform) draw.
    mini = planted_series("mini", "bias", 0.0, 2000, SEED)
    mini_counts = np.bincount(_values(mini.history, "mini").ravel(), minlength=32)[1:32]
    assert np.all(np.abs(mini_counts / mini_counts.sum() - 1 / 31) < 0.01)

    numbers = planted_series("numbers3", "bias", 0.0, 3000, SEED)
    digits = np.bincount(_values(numbers.history, "numbers3").ravel(), minlength=10)
    assert np.all(np.abs(digits / digits.sum() - 0.1) < 0.02)

    # Case 2b: the same seed reproduces the data; a different seed does not.
    again = planted_series("mini", "bias", 0.0, 2000, SEED)
    pd.testing.assert_frame_equal(mini.history, again.history)
    other = planted_series("mini", "bias", 0.0, 2000, SEED + 1)
    assert not np.array_equal(_values(mini.history, "mini"), _values(other.history, "mini"))


def test_oracle_reaches_the_returned_ceiling() -> None:
    # Case 3: the true-probability predictor attains the returned ceiling.
    result = planted_series("numbers3", "bias", 0.7, 4000, SEED)
    actual = _values(result.history, "numbers3")
    assert result.optimal.shape == actual.shape
    hits = float((np.abs(result.optimal - actual) <= 1).mean())
    assert hits == pytest.approx(result.ceiling, abs=0.05)
