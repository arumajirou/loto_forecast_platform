"""Tests for spec 011 (integer PMF and ±1-optimal point forecast). Synthetic data only."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from loto.combinatorics.estimate import uniform_outcomes
from loto.evaluation.null_controls import ControlConfig, Forecast, decide, run_controls
from loto.evaluation.theory_general import position_pmf, theoretical_bounds
from loto.game.geometry import geometry_for, known_games
from loto.probabilistic.integer_pmf import (
    decode_hit_pm1,
    game_pmf_from_quantiles,
    hit_pm1_point,
    probs_to_pmf,
    quantiles_to_pmf,
)
from loto.probabilistic.pmf import InvalidProbability

LEVELS_13 = [0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
LEVELS_9 = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
DIGITS = np.arange(10)


def fair_pmf(game: str) -> np.ndarray:
    geometry = geometry_for(game)
    exact = position_pmf(geometry)
    return np.array(
        [[float(exact[p + 1][v]) for v in geometry.values] for p in range(geometry.positions)]
    )


def fair_quantiles(game: str, levels: Sequence[float]) -> np.ndarray:
    """Exact quantiles of the fair-draw law with each number spread over k ± 0.5."""
    geometry = geometry_for(game)
    edges = np.arange(geometry.value_min, geometry.value_max + 2) - 0.5
    rows = []
    for row in fair_pmf(game):
        used = np.flatnonzero(row)
        first, last = used[0], used[-1]
        cdf = np.concatenate([[0.0], np.cumsum(row[first : last + 1])])
        rows.append(np.interp(levels, cdf, edges[first : last + 2]))
    return np.array(rows)


def expected_hit(game: str, points: Sequence[int]) -> float:
    values = np.array(geometry_for(game).values)
    rows = fair_pmf(game)
    return float(np.mean([rows[p][np.abs(values - k) <= 1].sum() for p, k in enumerate(points)]))


@st.composite
def pmf_rows(draw: st.DrawFn, positions: int, classes: int) -> np.ndarray:
    weight = st.floats(0.0, 1.0, allow_subnormal=False)
    rows = draw(
        st.lists(
            st.lists(weight, min_size=classes, max_size=classes).filter(lambda r: sum(r) > 0.01),
            min_size=positions,
            max_size=positions,
        )
    )
    array = np.array(rows)
    return array / array.sum(axis=1, keepdims=True)


# --- conversion ---------------------------------------------------------------------


@settings(max_examples=200, deadline=None)
@given(
    inside=st.floats(1.0, 31.0),
    others=st.lists(st.floats(-20.0, 60.0), min_size=8, max_size=8),
)
def test_pmf_rows_are_valid(inside: float, others: list[float]) -> None:
    quantiles = np.sort([inside, *others])[None, :]
    pmf = quantiles_to_pmf(quantiles, LEVELS_9, np.arange(1, 32))
    assert pmf.shape == (1, 31)
    assert (pmf >= 0.0).all()
    np.testing.assert_allclose(pmf.sum(axis=1), 1.0, rtol=0.0, atol=1e-9)


def test_pmf_matches_hand_calculation() -> None:
    # F: 0 at 0.5, 0.25 at 1.5, 0.75 at 3.5, 1 at 4.5
    pmf = quantiles_to_pmf(np.array([[1.5, 3.5]]), [0.25, 0.75], np.arange(1, 5))
    np.testing.assert_allclose(pmf, [[0.25, 0.25, 0.25, 0.25]], atol=1e-12)
    # F: 0 at 0.5, 0.2 at 2, 0.8 at 3, 1 at 4.5
    pmf = quantiles_to_pmf(np.array([[2.0, 3.0]]), [0.2, 0.8], np.arange(1, 5))
    np.testing.assert_allclose(
        pmf, [[0.2 / 1.5, 0.1 / 1.5 + 0.3, 0.3 + 0.1 / 1.5, 0.2 / 1.5]], atol=1e-12
    )


def test_tail_mass_reaches_support_edges() -> None:
    pmf = quantiles_to_pmf(np.array([[4.5, 5.5]]), [0.1, 0.9], np.arange(1, 10))[0]
    np.testing.assert_allclose(pmf[:4], 0.1 / 4, atol=1e-12)
    np.testing.assert_allclose(pmf[4], 0.8, atol=1e-12)
    np.testing.assert_allclose(pmf[5:], 0.1 / 4, atol=1e-12)


def test_equal_quantiles_become_point_mass() -> None:
    pmf = quantiles_to_pmf(np.array([[5.0, 5.0, 5.0]]), [0.1, 0.5, 0.9], np.arange(1, 10))[0]
    np.testing.assert_allclose(pmf[4], 0.8 + 2 * 0.1 * 0.5 / 4.5, atol=1e-12)
    np.testing.assert_allclose(pmf.sum(), 1.0, atol=1e-12)


@pytest.mark.parametrize(
    ("quantiles", "levels"),
    [
        ([[1.0, np.nan]], [0.1, 0.9]),
        ([[1.0, np.inf]], [0.1, 0.9]),
        ([[3.0, 2.0]], [0.1, 0.9]),
        ([[1.0, 2.0, 3.0]], [0.1, 0.9]),
        ([1.0, 2.0], [0.1, 0.9]),
        ([[1.0, 2.0]], [0.9, 0.1]),
        ([[1.0, 2.0]], [0.5, 0.5]),
        ([[1.0, 2.0]], [0.0, 0.9]),
        ([[1.0, 2.0]], [0.1, 1.0]),
        ([[1.0, 2.0]], [0.1, np.nan]),
    ],
)
def test_invalid_quantiles_rejected(quantiles: list, levels: list[float]) -> None:
    with pytest.raises(InvalidProbability):
        quantiles_to_pmf(np.array(quantiles), levels, DIGITS)


@pytest.mark.parametrize("support", [[1, 3, 4], [3, 2, 1], [1.5, 2.5], [[1, 2]], [4]])
def test_invalid_support_rejected(support: list) -> None:
    with pytest.raises(InvalidProbability):
        quantiles_to_pmf(np.array([[1.0, 2.0]]), [0.1, 0.9], np.array(support))


def test_clip_and_reject_out_of_support() -> None:
    pmf = quantiles_to_pmf(np.array([[-4.0, -2.0, 4.5]]), [0.2, 0.4, 0.6], DIGITS)[0]
    np.testing.assert_allclose(pmf[0], 0.4 + 0.2 / 5, atol=1e-12)
    np.testing.assert_allclose(pmf.sum(), 1.0, atol=1e-12)
    for row in ([-9.0, -8.0], [20.0, 30.0]):
        with pytest.raises(InvalidProbability, match="position 2"):
            quantiles_to_pmf(np.array([[4.0, 5.0], row]), [0.1, 0.9], DIGITS)


def test_outside_mass_moves_to_the_edge_number() -> None:
    """Known limit (design.md): a wide forecast centred on 4.5 gives an edge number, not 4."""
    wide = np.array([[-3.0, 0.0, 2.5, 4.5, 6.5, 9.0, 12.0]])
    levels = [0.05, 0.2, 0.35, 0.5, 0.65, 0.8, 0.95]
    pmf = quantiles_to_pmf(wide, levels, DIGITS)
    assert pmf[0, 0] > pmf[0, 1:9].max()  # all probability below -0.5 is counted for 0
    assert pmf[0, 9] > pmf[0, 1:9].max()
    assert hit_pm1_point(pmf, DIGITS).tolist() == [1]


def test_probs_to_pmf() -> None:
    pmf = probs_to_pmf(np.array([[0.2, 0.3, 0.5]]), np.array([3, 1, 99]), np.arange(1, 5))
    np.testing.assert_allclose(pmf, [[0.6, 0.0, 0.4, 0.0]], atol=1e-12)
    with pytest.raises(InvalidProbability):
        probs_to_pmf(np.array([[0.0, 0.0, 1.0]]), np.array([3, 1, 99]), np.arange(1, 5))
    with pytest.raises(InvalidProbability):
        probs_to_pmf(np.array([[0.5, 0.5]]), np.array([1, 1]), np.arange(1, 5))
    with pytest.raises(InvalidProbability):
        probs_to_pmf(np.array([[-0.5, 1.5]]), np.array([1, 2]), np.arange(1, 5))
    with pytest.raises(InvalidProbability):
        probs_to_pmf(np.array([[0.5, 0.5]]), np.array([1, 2, 3]), np.arange(1, 5))


# --- point forecast -----------------------------------------------------------------


@settings(max_examples=200, deadline=None)
@given(pmf=pmf_rows(positions=2, classes=10))
def test_point_is_window_maximum(pmf: np.ndarray) -> None:
    support = np.arange(3, 13)
    points = hit_pm1_point(pmf, support)
    for row, point in zip(pmf, points, strict=True):
        windows = [row[np.abs(support - k) <= 1].sum() for k in support]
        assert point in support
        assert row[np.abs(support - point) <= 1].sum() >= max(windows) - 2e-9


def test_tie_rule() -> None:
    assert hit_pm1_point(np.full((1, 10), 0.1), DIGITS).tolist() == [4]
    row = np.zeros((1, 10))
    row[0, [1, 6, 9]] = 0.4, 0.4, 0.2  # 0, 1, 2, 5, 6 and 7 all cover 0.4; 6 is closest on average
    assert hit_pm1_point(row, DIGITS).tolist() == [6]
    row = np.zeros((1, 10))
    row[0, [1, 4, 7]] = 0.4, 0.2, 0.4  # 2 and 6 also tie on expected absolute error
    assert hit_pm1_point(row, DIGITS).tolist() == [2]


@pytest.mark.parametrize("dtype", [np.int32, np.uint8, np.uint64])
def test_integer_type_of_support_does_not_matter(dtype: type) -> None:
    row = np.zeros((1, 10))
    row[0, [2, 4, 7, 8]] = 0.3, 0.25, 0.23, 0.22
    assert hit_pm1_point(row, DIGITS).tolist() == [3]
    assert hit_pm1_point(row, DIGITS.astype(dtype)).tolist() == [3]
    np.testing.assert_array_equal(probs_to_pmf(row, DIGITS.astype(dtype), DIGITS), row)


@settings(max_examples=60, deadline=None)
@given(data=st.data(), game=st.sampled_from(known_games()))
def test_decoded_outcome_is_legal(data: st.DataObject, game: str) -> None:
    geometry = geometry_for(game)
    number = st.floats(geometry.value_min, geometry.value_max)
    rows = []
    for position in range(geometry.positions):
        # One quantile is a number that can occur at this position, so the row is never rejected.
        possible = geometry.slot_values(position)[2] if geometry.family == "sections" else 7
        rows.append(np.sort([possible, *data.draw(st.lists(number, min_size=8, max_size=8))]))
    pmf = game_pmf_from_quantiles(np.array(rows), LEVELS_9, game)
    geometry.validate_outcome(decode_hit_pm1(pmf, game))


def test_illegal_optimum_uses_decoder() -> None:
    geometry = geometry_for("mini")
    pmf = fair_pmf("mini")
    pmf[0], pmf[1] = 0.0, 0.0
    pmf[0, 9], pmf[1, 9] = 1.0, 1.0  # both positions want number 10
    assert hit_pm1_point(pmf[:2], np.array(geometry.values)).tolist() == [10, 10]
    points = decode_hit_pm1(pmf, "mini")
    geometry.validate_outcome(points)
    assert abs(points[0] - 10) <= 1 and abs(points[1] - 10) <= 1  # no hit is lost
    assert points[2:] == list(theoretical_bounds("mini").tau_prediction[2:])


@pytest.mark.parametrize("game", known_games())
def test_fair_pmf_decodes_to_theory(game: str) -> None:
    assert decode_hit_pm1(fair_pmf(game), game) == list(theoretical_bounds(game).tau_prediction)


@pytest.mark.parametrize("game", known_games())
def test_position_support_per_game(game: str) -> None:
    geometry = geometry_for(game)
    pmf = game_pmf_from_quantiles(fair_quantiles(game, LEVELS_9), LEVELS_9, game)
    assert pmf.shape == (geometry.positions, geometry.universe_size)
    np.testing.assert_array_equal(pmf > 0.0, fair_pmf(game) > 0.0)
    with pytest.raises(InvalidProbability):
        game_pmf_from_quantiles(fair_quantiles(game, LEVELS_9)[1:], LEVELS_9, game)


# --- effect on synthetic draws ------------------------------------------------------


@pytest.mark.parametrize("levels", [LEVELS_13, LEVELS_9], ids=["13", "9"])
@pytest.mark.parametrize("game", known_games())
def test_exact_quantiles_reach_ceiling(game: str, levels: list[float]) -> None:
    pmf = game_pmf_from_quantiles(fair_quantiles(game, levels), levels, game)
    ceiling = theoretical_bounds(game).within_tau_ceiling
    assert expected_hit(game, decode_hit_pm1(pmf, game)) >= ceiling - 0.001


@pytest.mark.parametrize("game", known_games())
def test_gain_over_rounded_median(game: str) -> None:
    geometry = geometry_for(game)
    rng = np.random.default_rng(11)
    gains = []
    for run in range(50):
        draws = uniform_outcomes(game, n_samples=200, seed=1000 + run)
        jittered = draws + rng.uniform(-0.5, 0.5, draws.shape)
        quantiles = np.quantile(jittered, LEVELS_13, axis=0).T
        median = np.floor(quantiles[:, LEVELS_13.index(0.5)] + 0.5)
        median = np.clip(median, geometry.value_min, geometry.value_max).astype(int)
        points = decode_hit_pm1(game_pmf_from_quantiles(quantiles, LEVELS_13, game), game)
        gains.append(expected_hit(game, points) - expected_hit(game, median.tolist()))
    print(f"{game}: mean gain {np.mean(gains):+.4f}")
    minimum = 0.03 if geometry.family == "select" else -0.001
    assert np.mean(gains) >= minimum


def test_works_with_negative_controls() -> None:
    games = ("mini", "numbers3", "bingo5")
    histories = {}
    for game in games:
        rows = uniform_outcomes(game, n_samples=130, seed=5)
        frame = pd.DataFrame(rows, columns=geometry_for(game).column_names())
        frame.insert(0, "draw_date", pd.date_range("2020-01-01", periods=len(rows), freq="D"))
        frame.insert(0, "draw_no", np.arange(1, len(rows) + 1))
        histories[game] = frame

    def forecaster_for(game: str):  # type: ignore[no-untyped-def]
        columns = geometry_for(game).column_names()

        def forecast(batch: Sequence[pd.DataFrame]) -> Forecast:
            pmfs = [
                game_pmf_from_quantiles(
                    np.quantile(h[columns].to_numpy(dtype=float), LEVELS_9, axis=0).T,
                    LEVELS_9,
                    game,
                )
                for h in batch
            ]
            return Forecast(np.array([decode_hit_pm1(p, game) for p in pmfs]), np.array(pmfs))

        return forecast

    config = ControlConfig(holdout_size=10, eval_draws=60, min_train=50, seeds=(1, 2), n_boot=2000,
                           eval_draws_by_game=())  # fmt: skip
    report = run_controls(histories, forecaster_for, "history-quantiles", config)
    assert all(r.probabilistic != "NOT_PROVIDED" for r in report.real.values())
    decisions = decide(report, report.real_p_values())
    assert {d.outcome for d in decisions.values()} <= {"REJECTED", "INCONCLUSIVE"}


def test_pure_and_deterministic() -> None:
    quantiles = fair_quantiles("mini", LEVELS_9)
    before = quantiles.copy()
    first = game_pmf_from_quantiles(quantiles, LEVELS_9, "mini")
    kept = first.copy()
    assert decode_hit_pm1(first, "mini") == decode_hit_pm1(first, "mini")
    np.testing.assert_array_equal(first, game_pmf_from_quantiles(quantiles, LEVELS_9, "mini"))
    np.testing.assert_array_equal(quantiles, before)
    np.testing.assert_array_equal(first, kept)
