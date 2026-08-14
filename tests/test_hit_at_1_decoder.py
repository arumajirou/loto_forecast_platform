from __future__ import annotations

from itertools import combinations

import numpy as np
import pytest

from loto.evaluation.theory_general import position_pmf, theoretical_bounds
from loto.game.geometry import GameGeometry, geometry_for
from loto.probabilistic.decoder import (
    DecodeObjective,
    build_within_tau_utility,
    decode_digit_distribution,
    decode_select_distribution,
    decode_select_positions,
)


def _pmf_matrix(geometry: GameGeometry) -> np.ndarray:
    pmf = position_pmf(geometry)
    return np.asarray(
        [
            [float(pmf[slot][value]) for value in geometry.values]
            for slot in range(1, geometry.positions + 1)
        ],
        dtype=float,
    )


@pytest.mark.parametrize(
    ("game", "expected", "expected_hit"),
    [
        ("mini", [2, 8, 16, 24, 30], 0.29409396684146405),
        ("loto6", [2, 9, 18, 26, 35, 42], 0.23501935168651591),
        ("loto7", [2, 7, 13, 19, 25, 31, 36], 0.2922598539296832),
        ("bingo5", [2, 6, 12, 18, 23, 29, 35, 39], 0.28949324738798426),
    ],
)
def test_within_tau_decoder_reproduces_exact_iid_null_optimum(
    game: str, expected: list[int], expected_hit: float
) -> None:
    geometry = geometry_for(game)
    probabilities = _pmf_matrix(geometry)

    decoded = decode_select_distribution(
        probabilities,
        geometry,
        objective=DecodeObjective.WITHIN_TAU,
        tau=1,
    )

    assert decoded == expected
    geometry.validate_outcome(decoded)
    utility = build_within_tau_utility(probabilities, geometry, tau=1)
    indexes = [value - geometry.value_min for value in decoded]
    achieved = float(np.mean([utility[position, index] for position, index in enumerate(indexes)]))
    assert achieved == pytest.approx(expected_hit)
    assert achieved == pytest.approx(theoretical_bounds(geometry, tau=1).within_tau_ceiling)


def test_within_tau_decoder_matches_bruteforce_on_small_geometry() -> None:
    geometry = GameGeometry(
        key="small-select",
        family="select",
        positions=3,
        value_min=1,
        value_max=6,
    )
    probabilities = np.asarray(
        [
            [0.30, 0.25, 0.20, 0.10, 0.10, 0.05],
            [0.05, 0.10, 0.25, 0.30, 0.20, 0.10],
            [0.02, 0.03, 0.10, 0.20, 0.30, 0.35],
        ],
        dtype=float,
    )
    utility = build_within_tau_utility(probabilities, geometry, tau=1)

    decoded = decode_select_distribution(
        probabilities,
        geometry,
        objective=DecodeObjective.WITHIN_TAU,
        tau=1,
    )

    candidates: list[tuple[float, tuple[int, ...]]] = []
    for values in combinations(geometry.values, geometry.positions):
        score = sum(
            float(utility[position, value - geometry.value_min])
            for position, value in enumerate(values)
        )
        candidates.append((score, values))
    best_score = max(score for score, _ in candidates)
    expected = min(values for score, values in candidates if score == best_score)
    assert tuple(decoded) == expected


def test_digit_within_tau_decode_optimises_window_mass_not_point_argmax() -> None:
    geometry = geometry_for("numbers3")
    row = np.asarray([0.01, 0.01, 0.01, 0.24, 0.20, 0.23, 0.01, 0.01, 0.01, 0.27])
    probabilities = np.vstack([row, row, row])

    map_values = decode_digit_distribution(
        probabilities,
        geometry,
        objective=DecodeObjective.MAP,
    )
    within_tau_values = decode_digit_distribution(
        probabilities,
        geometry,
        objective=DecodeObjective.WITHIN_TAU,
        tau=1,
    )

    assert map_values == [9, 9, 9]
    assert within_tau_values == [4, 4, 4]
    geometry.validate_outcome(within_tau_values)


def test_numbers4_within_tau_decoder_validates_probability_matrix_shape() -> None:
    """Numbers4 output probabilities must be shape=(4,10)/finite/non-negative/positive-mass,
    enforced by the existing within_tau decoder (no new decoder introduced)."""
    geometry = geometry_for("numbers4")
    assert (geometry.positions, geometry.universe_size) == (4, 10)

    rng = np.random.default_rng(3)
    probabilities = rng.random((4, 10))

    decoded = decode_digit_distribution(
        probabilities,
        geometry,
        objective=DecodeObjective.WITHIN_TAU,
        tau=1,
    )

    assert len(decoded) == 4
    geometry.validate_outcome(decoded)

    utility = build_within_tau_utility(probabilities, geometry, tau=1)
    assert utility.shape == (4, 10)
    assert np.isfinite(utility).all()
    assert np.all(utility >= 0)

    wrong_shape = np.ones((3, 10))
    with pytest.raises(ValueError, match=r"expected \(4, 10\)"):
        decode_digit_distribution(
            wrong_shape, geometry, objective=DecodeObjective.WITHIN_TAU, tau=1
        )

    non_finite = np.ones((4, 10))
    non_finite[0, 0] = np.nan
    with pytest.raises(ValueError, match="finite"):
        decode_digit_distribution(non_finite, geometry, objective=DecodeObjective.WITHIN_TAU, tau=1)

    negative = np.ones((4, 10))
    negative[0, 0] = -0.1
    with pytest.raises(ValueError, match="non-negative"):
        decode_digit_distribution(negative, geometry, objective=DecodeObjective.WITHIN_TAU, tau=1)

    zero_mass = np.ones((4, 10))
    zero_mass[0, :] = 0.0
    with pytest.raises(ValueError, match="positive mass"):
        decode_digit_distribution(zero_mass, geometry, objective=DecodeObjective.WITHIN_TAU, tau=1)


def test_map_compatibility_api_keeps_existing_semantics() -> None:
    geometry = geometry_for("mini")
    probabilities = _pmf_matrix(geometry)

    assert decode_select_positions(probabilities, geometry) == decode_select_distribution(
        probabilities,
        geometry,
        objective=DecodeObjective.MAP,
    )


def test_within_tau_probability_validation_fails_closed() -> None:
    geometry = geometry_for("mini")
    probabilities = _pmf_matrix(geometry)

    bad = probabilities.copy()
    bad[0, 0] = np.nan
    with pytest.raises(ValueError, match="finite"):
        decode_select_distribution(bad, geometry, objective=DecodeObjective.WITHIN_TAU)

    bad = probabilities.copy()
    bad[0, 0] = -0.1
    with pytest.raises(ValueError, match="non-negative"):
        decode_select_distribution(bad, geometry, objective=DecodeObjective.WITHIN_TAU)

    with pytest.raises(ValueError, match="tau must be >= 0"):
        decode_select_distribution(
            probabilities,
            geometry,
            objective=DecodeObjective.WITHIN_TAU,
            tau=-1,
        )
