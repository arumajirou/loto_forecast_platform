"""T-5211 (issue 501): the categorical head starts from the fair draw distribution."""

from __future__ import annotations

import numpy as np
import pytest
from loto.probabilistic.models.fair_prior_categorical import FairPriorCategorical

from loto.evaluation.theory_general import position_pmf
from loto.game.geometry import geometry_for, known_games

GAMES_WITH_ZERO_SUPPORT: list[str] = ["loto6", "loto7", "mini", "bingo5"]


def fair_rows(game: str) -> np.ndarray:
    """Exact fair per-slot pmf as floats; rows follow geometry.values."""
    geometry = geometry_for(game)
    exact = position_pmf(geometry)
    return np.array(
        [[float(exact[p + 1][v]) for v in geometry.values] for p in range(geometry.positions)]
    )


@pytest.mark.parametrize("game", known_games())
def test_untrained_output_equals_fair_distribution_for_six_games(game: str) -> None:
    assert len(known_games()) == 6
    geometry = geometry_for(game)
    probs = FairPriorCategorical(game).probabilities()
    assert probs.shape == (geometry.positions, geometry.universe_size)
    assert (probs >= 0.0).all()
    np.testing.assert_allclose(probs, fair_rows(game), rtol=1e-12, atol=0.0)
    np.testing.assert_allclose(probs.sum(axis=1), np.ones(geometry.positions), rtol=1e-12)


def test_untrained_hand_computed_uniform_values() -> None:
    digits = FairPriorCategorical("numbers3").probabilities()
    assert digits.shape == (3, 10)
    np.testing.assert_allclose(digits, 0.1, rtol=1e-12)
    bingo = FairPriorCategorical("bingo5").probabilities()
    assert bingo.shape == (8, 40)
    np.testing.assert_allclose(bingo[0, :5], 0.2, rtol=1e-12)  # section 1: values 1..5
    assert (bingo[0, 5:] == 0.0).all()  # values 6..40 are outside the section


def test_outside_range_probability_is_exactly_zero() -> None:
    mini = FairPriorCategorical("mini").probabilities()  # 5 of 31: slot 1 band [1, 27]
    assert (mini[0, :27] > 0.0).all()
    assert (mini[0, 27:] == 0.0).all()  # values 28..31
    loto7 = FairPriorCategorical("loto7").probabilities()  # 7 of 37: slot 1 band [1, 31]
    assert (loto7[0, 31:] == 0.0).all()  # values 32..37


@pytest.mark.parametrize("game", GAMES_WITH_ZERO_SUPPORT)
def test_zero_support_matches_theory_exactly(game: str) -> None:
    fair = fair_rows(game)
    probs = FairPriorCategorical(game).probabilities()
    zero = fair == 0.0
    assert zero.any()
    assert (probs[zero] == 0.0).all()
    assert (probs[~zero] > 0.0).all()
