from __future__ import annotations

import numpy as np
import pytest

from loto.game.geometry import geometry_for
from loto.probabilistic.decoder import build_within_tau_utility, decode_select_distribution
from loto.probabilistic.native import NativePosterior
from loto.probabilistic.pmf import InvalidProbability, validate_mass


@pytest.mark.parametrize(
    "row",
    [
        [-1.0, 2.0, 3.0],
        [0.0, 0.0, 0.0],
        [np.nan, 1.0, 1.0],
        [np.inf, 1.0, 1.0],
        [-np.inf, 1.0, 1.0],
        [1e308, 1e308, 0.0],
    ],
)
def test_invalid_raw_mass(row: list[float]) -> None:
    with pytest.raises(InvalidProbability):
        validate_mass(np.array([row]))


@pytest.mark.parametrize("shape", [(0, 3), (3,), (1, 1), (1, 2, 3)])
def test_invalid_shape(shape: tuple[int, ...]) -> None:
    with pytest.raises(InvalidProbability):
        validate_mass(np.ones(shape))


def test_weights_preserve_zero() -> None:
    np.testing.assert_array_equal(
        validate_mass(np.array([[0.0, 2.0, 2.0]])),
        [[0.0, 0.5, 0.5]],
    )


def test_explicit_logits_are_stable() -> None:
    out = validate_mass(np.array([[1000.0, 1001.0]]), kind="logits")
    np.testing.assert_allclose(out, [[0.26894142137, 0.73105857863]])


@pytest.mark.parametrize("kind", ["pmf", "inclusion"])
def test_contract_mismatch(kind) -> None:
    with pytest.raises(InvalidProbability):
        validate_mass(np.array([[0.0, 2.0, 2.0]]), kind=kind)


def test_native_rejects_invalid_draw_hidden_by_average() -> None:
    with pytest.raises(InvalidProbability):
        NativePosterior(
            model_id="fixture",
            backend="fixture",
            family="digits",
            target_mode="digit_categorical",
            game="numbers3",
            probability_draws=np.array([[[-0.1, 1.1]], [[0.3, 0.7]]]),
        )


@pytest.mark.parametrize("game", ["mini", "loto6", "loto7", "bingo5", "numbers3", "numbers4"])
def test_large_tau_preserves_geometry(game: str) -> None:
    geometry = geometry_for(game)
    values = np.ones((geometry.positions, geometry.universe_size))
    if geometry.family == "sections":
        values = np.array(
            [geometry.candidate_mask(i) for i in range(geometry.positions)], dtype=float
        )
    utility = build_within_tau_utility(values, geometry, tau=1000)
    assert utility.shape == values.shape
    np.testing.assert_allclose(utility, 1.0)


def test_map_rejects_impossible_positive_support() -> None:
    geometry = geometry_for("mini")
    values = np.zeros((geometry.positions, geometry.universe_size))
    values[:, 0] = 1.0
    with pytest.raises(ValueError, match="no legal outcome"):
        decode_select_distribution(values, geometry)
