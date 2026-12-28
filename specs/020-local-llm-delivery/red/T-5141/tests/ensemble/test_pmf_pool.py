"""T-5141 (issue 494): pool positional pmfs with equal mean, shrunk weights and the fair member."""

from __future__ import annotations

import numpy as np
from loto.ensemble.pmf_pool import fit_weights, mix_pmf, pool_with_choice, uniform_member_pmf

from loto.evaluation.theory_general import position_pmf
from loto.game.geometry import geometry_for

MINI = geometry_for("mini")
POSITIONS = MINI.positions
NUMBERS = MINI.universe_size


def _fair_expected() -> np.ndarray:
    """Fair per-position pmf from theory_general, values as 0-based number indices."""
    pmf = position_pmf(MINI)
    return np.array(
        [[float(pmf[slot][value]) for value in MINI.values] for slot in range(1, POSITIONS + 1)]
    )


def _fair_argmin() -> np.ndarray:
    """Per-position number index (never 0) where the fair pmf has the least mass."""
    pmf = position_pmf(MINI)
    out: list[int] = []
    for slot in range(1, POSITIONS + 1):
        row = {value: pmf[slot][value] for value in MINI.values if value != MINI.value_min}
        out.append(min(row, key=row.get) - MINI.value_min)
    return np.array(out, dtype=int)


def _constructed_case(
    samples: int, seed: int, unused_pattern: np.ndarray, *, members: int = 3
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Member 0 puts 0.85 on number index 0; the other members are uniform.

    Tiny per-sample jitter keeps log-loss differences non-degenerate. Used outcomes are 1 at
    index 1::3 and 0 elsewhere; unused outcomes follow ``unused_pattern`` at every position.
    """
    rng = np.random.default_rng(seed)
    pmfs = np.full((samples, members, POSITIONS, NUMBERS), 1.0 / NUMBERS)
    pmfs[:, 0, :, 0] = 0.85
    pmfs[:, 0, :, 1:] = 0.15 / (NUMBERS - 1)
    pmfs += rng.normal(0.0, 0.002, size=pmfs.shape)
    np.clip(pmfs, 0.0, None, out=pmfs)
    pmfs /= pmfs.sum(axis=-1, keepdims=True)
    used = np.zeros((samples, POSITIONS), dtype=int)
    used[1::3] = 1
    unused = np.tile(unused_pattern[None, :], (samples, 1))
    return pmfs, used, pmfs, unused


def test_pool_is_normalized_and_one_member_returns_itself() -> None:
    pmfs, outcomes, unused_pmfs, unused_outcomes = _constructed_case(
        6, 7, _fair_argmin(), members=2
    )
    weights = fit_weights(pmfs, outcomes, MINI)
    assert weights.shape == (3,)
    assert float(weights.min()) >= 0.0
    assert abs(float(weights.sum()) - 1.0) < 1e-9
    mixed = mix_pmf(pmfs, weights, uniform_member_pmf(MINI))
    assert mixed.shape == (6, POSITIONS, NUMBERS)
    assert float(mixed.min()) >= 0.0
    np.testing.assert_allclose(mixed.sum(axis=-1), np.ones((6, POSITIONS)), atol=1e-12)
    got = pool_with_choice(
        pmfs, outcomes, MINI, unused_member_pmf=unused_pmfs, unused_outcomes=unused_outcomes
    )
    assert float(got.min()) >= 0.0
    np.testing.assert_allclose(got.sum(axis=-1), np.ones((6, POSITIONS)), atol=1e-12)
    one = pmfs[:, :1]
    alone = pool_with_choice(
        one, outcomes, MINI, unused_member_pmf=one, unused_outcomes=unused_outcomes
    )
    np.testing.assert_array_equal(alone, pmfs[:, 0])


def test_fair_member_is_the_theory_distribution() -> None:
    uniform = uniform_member_pmf(MINI)
    assert uniform.shape == (POSITIONS, NUMBERS)
    np.testing.assert_allclose(uniform, _fair_expected(), rtol=1e-12, atol=1e-15)
    np.testing.assert_allclose(uniform.sum(axis=-1), np.ones(POSITIONS), atol=1e-12)


def test_no_signal_weights_do_not_win_frequently() -> None:
    rng = np.random.default_rng(494)
    false_wins = 0
    for _ in range(300):
        pmfs = 1.0 / NUMBERS + rng.normal(0.0, 0.02, size=(30, 3, POSITIONS, NUMBERS))
        np.clip(pmfs, 0.0, None, out=pmfs)
        pmfs /= pmfs.sum(axis=-1, keepdims=True)
        outcomes = rng.integers(0, NUMBERS, size=(30, POSITIONS))
        got = pool_with_choice(
            pmfs, outcomes, MINI, unused_member_pmf=pmfs, unused_outcomes=outcomes
        )
        equal = pmfs.mean(axis=1)
        weighted = mix_pmf(pmfs, fit_weights(pmfs, outcomes, MINI), uniform_member_pmf(MINI))
        if not np.allclose(got, equal, atol=1e-9, rtol=1e-9) and np.allclose(
            got, weighted, atol=1e-9, rtol=1e-9
        ):
            false_wins += 1
    assert false_wins <= 30


def test_weights_win_on_unused_draws_when_one_member_has_signal() -> None:
    pmfs, outcomes, unused_pmfs, unused_outcomes = _constructed_case(
        8, 7, np.zeros(POSITIONS, dtype=int)
    )
    weights = fit_weights(pmfs, outcomes, MINI)
    assert float(weights[0]) >= float(weights.max())
    assert float(weights[0]) > float(weights[1:].max())
    got = pool_with_choice(
        pmfs, outcomes, MINI, unused_member_pmf=unused_pmfs, unused_outcomes=unused_outcomes
    )
    np.testing.assert_allclose(
        got, mix_pmf(pmfs, weights, uniform_member_pmf(MINI)), atol=1e-9, rtol=1e-9
    )
    assert not np.allclose(got, pmfs.mean(axis=1), atol=1e-6, rtol=1e-6)


def test_default_is_equal_mean_when_weights_do_not_win_on_unused_draws() -> None:
    pmfs, outcomes, unused_pmfs, unused_outcomes = _constructed_case(8, 7, _fair_argmin())
    got = pool_with_choice(
        pmfs, outcomes, MINI, unused_member_pmf=unused_pmfs, unused_outcomes=unused_outcomes
    )
    np.testing.assert_allclose(got, pmfs.mean(axis=1), atol=1e-12, rtol=1e-12)
    weights = fit_weights(pmfs, outcomes, MINI)
    assert not np.allclose(
        got, mix_pmf(pmfs, weights, uniform_member_pmf(MINI)), atol=1e-6, rtol=1e-6
    )
