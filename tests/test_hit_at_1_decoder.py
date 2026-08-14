from __future__ import annotations

from itertools import combinations

import numpy as np
import pytest

from loto.evaluation.theory_general import position_pmf, theoretical_bounds
from loto.game.geometry import GameGeometry, geometry_for
from loto.probabilistic.decoder import (
    DecodeObjective,
    _validate_direct_utility_surface,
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


def test_exact_match_path_uses_within_tau_convolution() -> None:
    """Test A: the exact-PMF path (DecodeObjective.WITHIN_TAU) must still convolve a true PMF
    with the tau window -- unchanged existing behaviour, re-asserted explicitly here."""
    geometry = geometry_for("numbers3")
    row = np.asarray([0.01, 0.01, 0.01, 0.24, 0.20, 0.23, 0.01, 0.01, 0.01, 0.27])
    probabilities = np.vstack([row, row, row])

    decoded = decode_digit_distribution(
        probabilities, geometry, objective=DecodeObjective.WITHIN_TAU, tau=1
    )
    utility = build_within_tau_utility(probabilities, geometry, tau=1)
    assert decoded == [int(np.argmax(utility[slot])) for slot in range(geometry.positions)]
    assert decoded == [4, 4, 4]
    assert decoded != [int(np.argmax(row))]  # raw argmax(row) is value 9, not the windowed pick


def test_direct_utility_path_is_not_convolved_again() -> None:
    """Test B: DIRECT_UTILITY must decode the provided surface as-is -- no second convolution
    is applied on top of an already-computed within-tau utility."""
    geometry = geometry_for("numbers3")
    # q(c) already represents P(|Y-c|<=tau); its raw argmax must be selected verbatim.
    q_row = np.asarray([0.50, 0.00, 0.00, 0.00, 0.30, 0.30, 0.30, 0.00, 0.00, 0.00])
    q_matrix = np.vstack([q_row, q_row, q_row])

    direct = decode_digit_distribution(
        q_matrix, geometry, objective=DecodeObjective.DIRECT_UTILITY, tau=1
    )
    # Re-convolving q_matrix (as WITHIN_TAU would) shifts the optimum to value 5, not value 0.
    reconvolved = decode_digit_distribution(
        q_matrix, geometry, objective=DecodeObjective.WITHIN_TAU, tau=1
    )
    assert direct == [0, 0, 0]
    assert reconvolved == [5, 5, 5]
    assert direct != reconvolved


def test_direct_utility_argmax_diverges_from_convolved_argmax_digits() -> None:
    """Test C: construct q where argmax(q) != argmax(convolve(q)) and prove the within_tau
    target path (DIRECT_UTILITY) selects argmax(q), not the convolved optimum."""
    geometry = geometry_for("numbers4")
    q_row = np.asarray([0.60, 0.00, 0.00, 0.00, 0.25, 0.25, 0.25, 0.00, 0.00, 0.00])
    q_matrix = np.vstack([q_row] * geometry.positions)

    raw_argmax = int(np.argmax(q_row))
    convolved = build_within_tau_utility(q_matrix, geometry, tau=1)
    convolved_argmax = int(np.argmax(convolved[0]))
    assert raw_argmax != convolved_argmax

    direct = decode_digit_distribution(
        q_matrix, geometry, objective=DecodeObjective.DIRECT_UTILITY, tau=1
    )
    assert direct == [raw_argmax] * geometry.positions
    assert direct != [convolved_argmax] * geometry.positions


def test_direct_utility_argmax_diverges_from_convolved_argmax_select() -> None:
    """Test C (select-game variant): the additive-DP direct-utility path must use raw q(c)
    scores, not a re-convolved surface, when solving for the strictly increasing sequence."""
    geometry = GameGeometry(
        key="small-select", family="select", positions=3, value_min=1, value_max=6
    )
    # Each row has one isolated unit-mass candidate; the unconvolved DP must pick exactly those
    # three indices (0, 2, 5), since they are each row's only nonzero entry.
    q_matrix = np.asarray(
        [
            [0.9, 0.0, 0.0, 0.0, 0.0, 0.0],
            [0.0, 0.0, 0.9, 0.0, 0.0, 0.0],
            [0.0, 0.0, 0.0, 0.0, 0.0, 0.9],
        ],
        dtype=float,
    )

    direct = decode_select_distribution(
        q_matrix, geometry, objective=DecodeObjective.DIRECT_UTILITY, tau=1
    )
    assert direct == [1, 3, 6]

    # Simulate the double-application bug: convolve q_matrix (as WITHIN_TAU would) and feed that
    # spread-out surface into the direct-utility decoder. Convolution smears mass onto adjacent
    # candidates, creating ties that shift the DP's optimum away from the raw-argmax picks.
    convolved = build_within_tau_utility(q_matrix, geometry, tau=1)
    reconvolved_pick = decode_select_distribution(
        convolved, geometry, objective=DecodeObjective.DIRECT_UTILITY, tau=1
    )
    assert reconvolved_pick == [1, 2, 5]
    assert direct != reconvolved_pick


def test_numbers4_direct_utility_surface_validation() -> None:
    """Test D: shape=(4,10) validation still holds for the direct-utility surface, using the
    dedicated non-normalizing validator (finite, [0,1]-bounded, positive usable score)."""
    geometry = geometry_for("numbers4")
    assert (geometry.positions, geometry.universe_size) == (4, 10)

    rng = np.random.default_rng(9)
    q = rng.random((4, 10))
    validated = _validate_direct_utility_surface(q, geometry)
    np.testing.assert_array_equal(validated, q)  # no row-sum renormalisation applied

    wrong_shape = np.ones((3, 10))
    with pytest.raises(ValueError, match=r"expected \(4, 10\)"):
        _validate_direct_utility_surface(wrong_shape, geometry)

    non_finite = np.ones((4, 10)) * 0.5
    non_finite[0, 0] = np.nan
    with pytest.raises(ValueError, match="finite"):
        _validate_direct_utility_surface(non_finite, geometry)

    out_of_range = np.ones((4, 10)) * 0.5
    out_of_range[0, 0] = 1.5
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        _validate_direct_utility_surface(out_of_range, geometry)

    negative = np.ones((4, 10)) * 0.5
    negative[0, 0] = -0.1
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        _validate_direct_utility_surface(negative, geometry)

    zero_row = np.ones((4, 10)) * 0.5
    zero_row[0, :] = 0.0
    with pytest.raises(ValueError, match="positive usable score"):
        _validate_direct_utility_surface(zero_row, geometry)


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
