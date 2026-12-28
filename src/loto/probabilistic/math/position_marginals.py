"""Exact position probabilities for a conditional Bernoulli law (T-5151)."""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np

from loto.probabilistic.math.elementary_symmetric import log_elementary_symmetric_table
from loto.probabilistic.math.logspace_dp import (
    FloatArray,
    as_log_weight_array,
    logsumexp_terms,
    validate_cardinality,
)


def _suffix_table(values: FloatArray, cardinality: int) -> FloatArray:
    """Build a stable suffix DP table for elementary symmetric polynomials.

    ``table[i, j]`` is the log of the degree-``j`` elementary symmetric
    polynomial over the last ``values.size - i`` weights.
    """

    table = np.full((values.size + 1, cardinality + 1), -np.inf, dtype=np.float64)
    table[:, 0] = 0.0
    for i in range(values.size - 1, -1, -1):
        upper = min(values.size - i, cardinality)
        for j in range(1, upper + 1):
            table[i, j] = np.logaddexp(
                table[i + 1, j],
                table[i + 1, j - 1] + values[i],
            )
    return table


def position_marginals(
    log_weights: Iterable[float] | FloatArray,
    cardinality: int,
) -> FloatArray:
    """Return ``P(p-th smallest selected index == v)`` for every position and item."""

    values = as_log_weight_array(log_weights)
    validate_cardinality(values.size, cardinality)
    n_items = values.size
    if cardinality == 0:
        return np.zeros((0, n_items), dtype=np.float64)
    if cardinality == n_items:
        matrix = np.zeros((cardinality, n_items), dtype=np.float64)
        np.fill_diagonal(matrix, 1.0)
        return matrix

    prefix = log_elementary_symmetric_table(values, cardinality)
    suffix = _suffix_table(values, cardinality)
    log_normalizer = float(prefix[n_items, cardinality])
    if not np.isfinite(log_normalizer):
        raise ValueError("normalizer is zero for the requested cardinality")

    matrix = np.zeros((cardinality, n_items), dtype=np.float64)
    for position in range(1, cardinality + 1):
        degree = cardinality - position
        for index in range(n_items):
            term = (
                prefix[index, position - 1]
                + values[index]
                + suffix[index + 1, degree]
                - log_normalizer
            )
            log_probability = logsumexp_terms([term])
            matrix[position - 1, index] = (
                0.0 if np.isneginf(log_probability) else float(np.exp(log_probability))
            )
    return np.clip(matrix, 0.0, 1.0)


def averaged_position_marginals(
    log_weight_samples: FloatArray,
    cardinality: int,
) -> FloatArray:
    """Average per-sample position marginals; never average the weights first."""

    samples = np.asarray(log_weight_samples, dtype=np.float64)
    if samples.ndim != 2:
        raise ValueError("log_weight_samples must be two-dimensional")
    matrices = [position_marginals(row, cardinality) for row in samples]
    return np.mean(matrices, axis=0)
