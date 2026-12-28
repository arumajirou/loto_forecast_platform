"""T-5201 (issue 500): planted rules at strength 0..1 and the reachable Hit@±1."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from loto.evaluation.planted_series import planted_draws, reachable_hit_pm1

from loto.evaluation.theory_general import theoretical_bounds
from loto.game.geometry import geometry_for

GAMES = ("mini", "loto6", "loto7", "bingo5", "numbers3", "numbers4")
RULES = ("number_bias", "previous_dependence", "periodic", "onset")


def _values(frame: pd.DataFrame, game: str) -> np.ndarray:
    """Position values of ``frame`` as one flat integer array."""
    columns = geometry_for(game).column_names()
    return frame[columns].to_numpy(dtype=int).ravel()


def test_every_draw_is_legal_for_six_games() -> None:
    for game in GAMES:
        geometry = geometry_for(game)
        for rule in RULES:
            frame = planted_draws(game, rule, 0.5, 40, 7)
            assert list(frame.columns) == ["draw_no", "draw_date", *geometry.column_names()]
            assert frame["draw_no"].tolist() == list(range(1, 41))
            for row in frame[geometry.column_names()].to_numpy(dtype=int).tolist():
                geometry.validate_outcome(row)


def test_strength_zero_is_fair_and_the_seed_decides_the_data() -> None:
    first = planted_draws("numbers4", "number_bias", 0.0, 2000, 11)
    again = planted_draws("numbers4", "number_bias", 0.0, 2000, 11)
    other = planted_draws("numbers4", "number_bias", 0.0, 2000, 12)
    pd.testing.assert_frame_equal(first, again)
    assert not first.equals(other)
    digits = _values(first, "numbers4")
    counts = np.bincount(digits, minlength=10) / digits.size
    assert np.all(np.abs(counts - 0.1) < 0.03)
    mini = planted_draws("mini", "previous_dependence", 0.0, 2000, 5)
    mini_values = _values(mini, "mini")
    mini_counts = np.bincount(mini_values, minlength=32)[1:] / mini_values.size
    assert np.all(np.abs(mini_counts - 5 / 31) < 0.02)


def test_oracle_reaches_the_returned_ceiling_within_sampling_error() -> None:
    for game in GAMES:
        ceiling = reachable_hit_pm1(game, "number_bias", 0.0)
        theory = theoretical_bounds(game, tau=1).within_tau_ceiling
        assert ceiling == pytest.approx(theory)
    frame = planted_draws("numbers4", "number_bias", 0.5, 3000, 3)
    actual = frame[["d1", "d2", "d3", "d4"]].to_numpy(dtype=int)
    predicted = np.ones(actual.shape, dtype=int)
    hits = np.abs(predicted - actual) <= 1
    assert hits.mean() == pytest.approx(0.65, abs=0.04)
    assert reachable_hit_pm1("numbers4", "number_bias", 0.5) == pytest.approx(0.65)
