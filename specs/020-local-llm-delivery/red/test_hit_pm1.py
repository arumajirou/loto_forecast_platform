"""T-5001 (issue 480): one integer rule for every Hit@±1 score."""

# ruff: noqa: I001  (the module under test does not exist before the card is done)
from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.hit_pm1 import HIT_ROUNDING, hit_pm1_matrix, to_integer_forecast
from loto.evaluation.theory_general import position_pmf, theoretical_bounds
from loto.game.geometry import geometry_for, known_games


def test_rounding_label_is_versioned() -> None:
    assert HIT_ROUNDING == "half_up_v1"


def test_rounds_half_up_not_half_even() -> None:
    values = np.array([0.5, 1.5, 2.5, 16.3, 16.5, 16.7])
    np.testing.assert_array_equal(to_integer_forecast(values), [1, 2, 3, 16, 17, 17])


def test_rounds_negative_values_with_floor_rule() -> None:
    np.testing.assert_array_equal(to_integer_forecast(np.array([-0.5, -0.6, -1.5])), [0, -1, -1])


def test_rounding_does_not_clip_or_change_input() -> None:
    values = np.array([[-3.2, 99.6]])
    result = to_integer_forecast(values)
    np.testing.assert_array_equal(result, [[-3, 100]])
    np.testing.assert_array_equal(values, [[-3.2, 99.6]])
    assert result.shape == (1, 2)


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_rounding_rejects_non_finite(bad: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        to_integer_forecast(np.array([1.0, bad]))


def test_hit_matrix_covers_exactly_three_integers() -> None:
    actual = np.array([[14, 15, 16, 17, 18]])
    predicted = np.full((1, 5), 16)
    result = hit_pm1_matrix(actual, predicted)
    assert result.dtype == np.bool_
    np.testing.assert_array_equal(result, [[False, True, True, True, False]])


def test_hit_matrix_accepts_vectors_and_seed_tensors() -> None:
    assert hit_pm1_matrix(np.array([1, 5]), np.array([2, 9])).tolist() == [True, False]
    tensor = np.zeros((2, 3, 4))
    assert hit_pm1_matrix(tensor, tensor).shape == (2, 3, 4)


def test_hit_matrix_supports_other_tolerances() -> None:
    actual = np.array([[1, 2, 3]])
    predicted = np.array([[1, 3, 5]])
    assert hit_pm1_matrix(actual, predicted, tau=0).tolist() == [[True, False, False]]
    assert hit_pm1_matrix(actual, predicted, tau=2).tolist() == [[True, True, True]]


def test_hit_matrix_rejects_fractional_predictions() -> None:
    with pytest.raises(ValueError, match="integer"):
        hit_pm1_matrix(np.array([[16]]), np.array([[16.3]]))


def test_hit_matrix_rejects_shape_mismatch_instead_of_broadcasting() -> None:
    with pytest.raises(ValueError, match="shape"):
        hit_pm1_matrix(np.array([[1, 2]]), np.array([[1], [2]]))


@pytest.mark.parametrize("side", ["actual", "predicted"])
def test_hit_matrix_rejects_non_finite(side: str) -> None:
    arrays = {"actual": np.array([[1.0]]), "predicted": np.array([[1.0]])}
    arrays[side] = np.array([[np.nan]])
    with pytest.raises(ValueError, match="finite"):
        hit_pm1_matrix(**arrays)


@pytest.mark.parametrize("game", known_games())
def test_best_constant_reaches_the_theoretical_ceiling(game: str) -> None:
    geometry = geometry_for(game)
    bounds = theoretical_bounds(game)
    expected = []
    for slot, row in position_pmf(geometry).items():
        actual = np.array(list(row), dtype=float)
        weight = np.array([float(p) for p in row.values()])
        predicted = np.full(actual.shape, bounds.tau_prediction[slot - 1])
        expected.append(float((hit_pm1_matrix(actual, predicted) * weight).sum()))
    assert np.mean(expected) == pytest.approx(bounds.within_tau_ceiling, abs=1e-12)
