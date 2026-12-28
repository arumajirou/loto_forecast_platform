"""T-5141 (issue 494): combine per-position PMFs at the distribution level."""

from __future__ import annotations

import numpy as np
from loto.ensemble.pmf_pool import combine, fit_weights, pool, uniform_pmf

MEMBERS = 3
POSITIONS = 2
NUMBERS = 5
SAMPLES = 40


def _random_pmfs(
    rng: np.random.Generator,
    samples: int,
    members: int,
    positions: int,
    numbers: int,
) -> np.ndarray:
    flat = rng.dirichlet(np.ones(numbers), size=samples * members * positions)
    return flat.reshape(samples, members, positions, numbers)


def _logloss(pmfs: np.ndarray, weights: np.ndarray, targets: np.ndarray) -> float:
    comb = np.einsum("smpn,m->spn", pmfs, weights)
    pick = np.take_along_axis(comb, targets[..., None], axis=2)[..., 0]
    return float(-np.mean(np.log(pick)))


def _combine_samples(pmfs: np.ndarray, weights: np.ndarray) -> np.ndarray:
    return np.einsum("smpn,m->spn", pmfs, weights)


def _constructed_case(win: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    members, positions, numbers, samples = 2, 2, 4, 6
    pmfs = np.zeros((samples, members, positions, numbers))
    pmfs[:, 0] = 0.05
    pmfs[:, 0, :, :, 0] = 0.85
    pmfs[:, 1] = 1.0 / numbers
    targets = np.zeros((samples, positions), dtype=int)
    eval_targets = np.full((samples, positions), 0 if win else 1, dtype=int)
    return pmfs, targets, eval_targets


def test_combine_is_probability_distribution() -> None:
    rng = np.random.default_rng(7)
    pmfs = rng.dirichlet(np.ones(NUMBERS), size=MEMBERS * POSITIONS)
    pmfs = pmfs.reshape(MEMBERS, POSITIONS, NUMBERS)
    combined = combine(pmfs)
    assert combined.shape == (POSITIONS, NUMBERS)
    assert np.all(combined >= 0.0)
    np.testing.assert_allclose(combined.sum(axis=1), np.ones(POSITIONS))
    np.testing.assert_allclose(combined, pmfs.mean(axis=0))
    equal_w = np.full(MEMBERS, 1.0 / MEMBERS)
    np.testing.assert_allclose(combine(pmfs, equal_w), combined)


def test_single_member_returns_itself() -> None:
    rng = np.random.default_rng(3)
    one = rng.dirichlet(np.ones(NUMBERS), size=POSITIONS).reshape(1, POSITIONS, NUMBERS)
    np.testing.assert_allclose(combine(one), one[0])
    fair = uniform_pmf(POSITIONS, NUMBERS)
    assert fair.shape == (POSITIONS, NUMBERS)
    np.testing.assert_allclose(fair, np.full((POSITIONS, NUMBERS), 1.0 / NUMBERS))


def test_no_signal_weights_do_not_win_often() -> None:
    equal_w = np.full(MEMBERS, 1.0 / MEMBERS)
    improvements: list[float] = []
    for seed in range(12):
        rng = np.random.default_rng(100 + seed)
        pmfs = _random_pmfs(rng, SAMPLES, MEMBERS, POSITIONS, NUMBERS)
        targets = rng.integers(0, NUMBERS, size=(SAMPLES, POSITIONS))
        half = SAMPLES // 2
        w = fit_weights(pmfs[:half], targets[:half])
        assert w.shape == (MEMBERS,)
        assert np.all(w >= 0.0)
        np.testing.assert_allclose(w.sum(), 1.0)
        equal_ll = _logloss(pmfs[half:], equal_w, targets[half:])
        weighted_ll = _logloss(pmfs[half:], w, targets[half:])
        improvements.append((equal_ll - weighted_ll) / equal_ll)
    assert float(np.mean(improvements)) <= 0.05


def test_pool_defaults_to_equal_mean_when_weights_do_not_win() -> None:
    pmfs, targets, eval_targets = _constructed_case()
    equal_comb = _combine_samples(pmfs, np.full(2, 0.5))
    np.testing.assert_allclose(pool(pmfs, targets, eval_targets), equal_comb)


def test_pool_uses_weights_when_they_win_on_unused_draws() -> None:
    pmfs, targets, eval_targets = _constructed_case(win=True)
    w = fit_weights(pmfs, targets)
    assert w[0] > w[1]
    weighted_comb = _combine_samples(pmfs, w)
    equal_comb = _combine_samples(pmfs, np.full(2, 0.5))
    chosen = pool(pmfs, targets, eval_targets)
    np.testing.assert_allclose(chosen, weighted_comb)
    assert not np.allclose(chosen, equal_comb)
