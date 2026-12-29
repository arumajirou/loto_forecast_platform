"""T-5141 (issue 494): pool positional pmfs with equal mean, shrunk weights, fair member."""

from __future__ import annotations

from math import comb

import numpy as np

from loto.evaluation.theory_general import position_pmf
from loto.game.geometry import GameGeometry

_EPS = 1e-12


def uniform_member_pmf(geometry: GameGeometry) -> np.ndarray:
    """(P, N) exact uniform-draw pmf from theory_general.position_pmf.

    Row p, column j is P(position p+1 draws value_min + j). Every row sums to 1.
    """
    pmf = position_pmf(geometry)
    out = np.empty((geometry.positions, geometry.universe_size), dtype=float)
    for slot in range(1, geometry.positions + 1):
        row = pmf[slot]
        for j, value in enumerate(geometry.values):
            out[slot - 1, j] = float(row[value])
    return out


def _log_loss_per_sample(mixture: np.ndarray, outcomes: np.ndarray) -> np.ndarray:
    """Per-sample mean log loss of mixture (S, P, N) against outcomes (S, P)."""
    clipped = np.clip(mixture, _EPS, None)
    picks = np.take_along_axis(clipped, outcomes[:, :, None], axis=-1)
    return -np.log(picks[:, :, 0]).mean(axis=1)


def fit_weights(
    member_pmf: np.ndarray, outcomes: np.ndarray, geometry: GameGeometry, *, shrink: float = 0.5
) -> np.ndarray:
    """(M + 1,) shrunk log-loss weights; the last entry belongs to the fair member.

    For each candidate c (the M members, then the fair member) compute the mean log loss
    over samples and positions of -log(max(pmf at the outcome, 1e-12)); set
    w_ll = softmax(-loss); return w = (1 - shrink) * w_ll + shrink * full(M + 1, 1/(M+1)).
    Weights are non-negative and sum to 1.
    """
    pmf = np.asarray(member_pmf, dtype=float)
    obs = np.asarray(outcomes)
    samples, members, positions, numbers = pmf.shape
    fair = uniform_member_pmf(geometry)
    fair_stack = np.broadcast_to(fair[None, None], (samples, 1, positions, numbers))
    stacked = np.concatenate([pmf, fair_stack], axis=1)
    losses = np.array(
        [float(_log_loss_per_sample(stacked[:, c], obs).mean()) for c in range(members + 1)]
    )
    neg = -losses
    neg -= float(neg.max())
    w_ll = np.exp(neg)
    w_ll /= float(w_ll.sum())
    return (1.0 - shrink) * w_ll + shrink * np.full(members + 1, 1.0 / (members + 1))


def mix_pmf(member_pmf: np.ndarray, weights: np.ndarray, uniform: np.ndarray) -> np.ndarray:
    """weights has length M + 1; the last weight applies to uniform (P, N).

    Returns (S, P, N); every (sample, position) row is non-negative and sums to 1.
    """
    pmf = np.asarray(member_pmf, dtype=float)
    w = np.asarray(weights, dtype=float)
    fair = np.asarray(uniform, dtype=float)
    members = pmf.shape[1]
    base = np.einsum("m,smpn->spn", w[:members], pmf)
    return base + w[members] * fair[None, :, :]


def pool_with_choice(
    member_pmf: np.ndarray,
    outcomes: np.ndarray,
    geometry: GameGeometry,
    *,
    unused_member_pmf: np.ndarray,
    unused_outcomes: np.ndarray,
) -> np.ndarray:
    """Fit weights on (member_pmf, outcomes) and build equal-mean and weighted mixtures.

    On the unused draws compare the per-sample mean log loss of the weighted mixture
    against the equal mixture; return the weighted mixture only if it beats the equal mean
    by a one-sided sign test at the 5 % level, otherwise return the equal mean. If
    member_pmf has exactly one member, return that member unchanged as (S, P, N).
    """
    pmf = np.asarray(member_pmf, dtype=float)
    obs = np.asarray(outcomes)
    if pmf.shape[1] == 1:
        return pmf[:, 0].copy()
    weights = fit_weights(pmf, obs, geometry)
    equal = pmf.mean(axis=1)
    weighted = mix_pmf(pmf, weights, uniform_member_pmf(geometry))
    unused_obs = np.asarray(unused_outcomes)
    diff = _log_loss_per_sample(equal, unused_obs) - _log_loss_per_sample(weighted, unused_obs)
    n = int(diff.size)
    if n == 0:
        return equal
    wins = int(np.count_nonzero(diff > 0.0))
    p_value = sum(comb(n, i) for i in range(wins, n + 1)) / float(2**n)
    return weighted if p_value <= 0.05 else equal
