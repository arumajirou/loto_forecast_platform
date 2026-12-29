"""T-5151 (issue 495): exact position probabilities for a conditional Bernoulli law."""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from loto.probabilistic.math.position_marginals import (
    averaged_position_marginals,
    position_marginals,
)

from loto.probabilistic.math.elementary_symmetric import fixed_cardinality_marginals

N = 8
K = 3
WEIGHTS = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])
LOG_WEIGHTS = np.log(WEIGHTS)


def _enumerated_position_matrix(weights: np.ndarray, cardinality: int) -> np.ndarray:
    counts = np.zeros((cardinality, weights.size))
    total = 0.0
    for combo in itertools.combinations(range(weights.size), cardinality):
        product = float(np.prod(weights[list(combo)]))
        total += product
        for position, value in enumerate(combo, start=1):
            counts[position - 1, value] += product
    return counts / total


def test_case1_matches_full_enumeration() -> None:
    matrix = position_marginals(LOG_WEIGHTS, K)
    assert matrix.shape == (K, N)
    expected = _enumerated_position_matrix(WEIGHTS, K)
    np.testing.assert_allclose(matrix, expected, atol=1e-12, rtol=0.0)


def test_case2_rows_sum_to_one_and_columns_are_inclusion() -> None:
    matrix = position_marginals(LOG_WEIGHTS, K)
    np.testing.assert_allclose(matrix.sum(axis=1), np.ones(K), atol=1e-12, rtol=0.0)
    inclusion = fixed_cardinality_marginals(LOG_WEIGHTS, K)
    np.testing.assert_allclose(matrix.sum(axis=0), inclusion, atol=1e-12, rtol=0.0)


def test_case3_equal_weights_give_order_statistic_distribution() -> None:
    matrix = position_marginals(np.zeros(N), K)
    assert matrix[0, 0] == pytest.approx(21.0 / 56.0)
    assert matrix[1, 3] == pytest.approx(12.0 / 56.0)
    assert matrix[2, 7] == pytest.approx(21.0 / 56.0)
    expected = np.zeros((K, N))
    for p in range(1, K + 1):
        for v in range(1, N + 1):
            expected[p - 1, v - 1] = (
                math.comb(v - 1, p - 1) * math.comb(N - v, K - p) / math.comb(N, K)
            )
    np.testing.assert_allclose(matrix, expected, atol=1e-12, rtol=0.0)


def test_case4_averages_after_marginals_and_stays_finite() -> None:
    samples = np.stack(
        [
            np.array([10.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]),
            np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 10.0]),
            np.arange(8.0),
        ]
    )
    averaged = averaged_position_marginals(samples, K)
    per_sample = np.stack([position_marginals(row, K) for row in samples])
    np.testing.assert_allclose(averaged, per_sample.mean(axis=0), atol=1e-12, rtol=0.0)
    naive = position_marginals(samples.mean(axis=0), K)
    assert not np.allclose(averaged, naive, atol=1e-9)
    extreme = np.array([0.0, -690.0, 690.0, -300.0, 300.0, -100.0, 100.0, 0.0])
    finite = position_marginals(extreme, K)
    assert finite.shape == (K, N)
    assert np.all(np.isfinite(finite))
