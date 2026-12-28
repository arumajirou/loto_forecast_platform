"""T-5212 (issue 501): penalised training with a nested time split inside the training segment."""

from __future__ import annotations

import math

import numpy as np
import pytest

from loto.game.geometry import geometry_for
from loto.probabilistic.models.fair_prior_categorical import FairPriorCategorical

GAME = "numbers3"
GEOMETRY = geometry_for(GAME)
VALUES: np.ndarray = np.asarray(GEOMETRY.values)
POSITIONS = GEOMETRY.positions
UNIFORM_LL = math.log(10)  # hand: uniform pmf 1/10 per digit, -log(1/10)
PEAK_LL = math.log(4)  # hand: two peaks {0,1},{8,9}, each digit 1/4, -log(1/4)


def _ll(model: FairPriorCategorical, draws: np.ndarray) -> float:
    """Mean per-row log loss of the model on integer draws, via public probabilities()."""
    probs = model.probabilities()
    assert probs.shape == (POSITIONS, GEOMETRY.universe_size)
    idx = {int(v): i for i, v in enumerate(VALUES)}
    cols = np.array([idx[int(v)] for v in draws.ravel()]).reshape(draws.shape)
    picked = np.take_along_axis(probs, cols.T, axis=1).T  # (rows, positions)
    return float(-np.log(picked).mean())


def _two_peak(rng: np.random.Generator, n: int) -> np.ndarray:
    """Hand rule: each position is 0 or 1 with prob 1/2, else 8 or 9 with prob 1/2."""
    side = rng.integers(0, 2, size=(n, POSITIONS))
    digit = rng.integers(0, 2, size=(n, POSITIONS))
    return np.where(side == 0, digit, digit + 8)


def test_rule_free_training_does_not_beat_uniform_by_a_margin() -> None:
    rng = np.random.default_rng(7)
    train = rng.choice(VALUES, size=(120, POSITIONS))
    rng_eval = np.random.default_rng(99)
    eval_draws = rng_eval.choice(VALUES, size=(300, POSITIONS))
    beats = 0
    lls: list[float] = []
    for seed in range(40):
        model = FairPriorCategorical(GAME)
        model.fit(train, seed=seed)
        ll = _ll(model, eval_draws)
        lls.append(ll)
        if ll < UNIFORM_LL - 0.02:  # hand margin: 0.02 nats below uniform
            beats += 1
    # Hand binomial: under no signal the beat rate is ~0; 0.15 admits a few flips,
    # a model that systematically beats uniform on rule-free data cannot stay under it.
    assert beats / 40 <= 0.15
    assert float(np.mean(lls)) >= UNIFORM_LL - 0.005


def test_two_peak_rule_beats_a_normal_output() -> None:
    rng = np.random.default_rng(21)
    train = _two_peak(rng, 240)
    eval_draws = _two_peak(np.random.default_rng(22), 600)
    model = FairPriorCategorical(GAME)
    model.fit(train, seed=5)
    probs = model.probabilities()
    trained_ll = _ll(model, eval_draws)
    # Hand Gaussian baseline: rule mean 4.5, variance 0.25*(4.5^2+3.5^2)*2 = 16.25.
    mean, std = 4.5, math.sqrt(16.25)
    x = eval_draws.astype(float)
    per_row = np.log(std * math.sqrt(2 * math.pi)) + 0.5 * ((x - mean) / std) ** 2
    normal_ll = float(per_row.mean())
    assert trained_ll < normal_ll
    assert trained_ll < UNIFORM_LL
    assert trained_ll < 2.0  # hand: between PEAK_LL=1.386 and UNIFORM_LL=2.303
    # Hand: rule puts 1/2 mass on {0,1}; uniform puts 1/5; midpoint 1/4.
    assert (probs[:, 0] + probs[:, 1] > 0.25).all()
    assert (probs[:, 8] + probs[:, 9] > 0.25).all()


def test_rows_after_last_training_draw_are_never_read_and_seed_repeats() -> None:
    rng = np.random.default_rng(101)
    draws = rng.choice(VALUES, size=(60, POSITIONS))
    last = 48
    model = FairPriorCategorical(GAME)
    model.fit(draws, seed=11, last_train=last)
    first = model.probabilities()
    again = FairPriorCategorical(GAME)
    again.fit(draws, seed=11, last_train=last)
    np.testing.assert_array_equal(first, again.probabilities())
    polluted = draws.copy()
    polluted[last:] = np.random.default_rng(102).choice(VALUES, size=(60 - last, POSITIONS))
    other = FairPriorCategorical(GAME)
    other.fit(polluted, seed=11, last_train=last)
    np.testing.assert_array_equal(first, other.probabilities())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
