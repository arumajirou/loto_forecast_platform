"""Per-position prediction sets: coverage and mean set size per position."""

from __future__ import annotations

import numpy as np

from loto.evaluation.conformal import _conformal_quantile


def _true_ranks(pmf: np.ndarray, actual: np.ndarray) -> np.ndarray:
    """0-based descending-probability rank of the true entry in each pmf row.

    ``pmf`` is ``(n, universe)``; ``actual`` is ``(n,)`` of 1-based game numbers,
    so the universe axis index is ``actual - 1``. No ties are assumed.
    """
    index = (actual - 1)[:, None]
    order = np.argsort(-pmf, axis=1, kind="stable")
    rank = np.argsort(order, axis=1, kind="stable")
    return np.take_along_axis(rank, index, axis=1)[:, 0]


def position_sets(
    calibration_actual: np.ndarray,  # (n_cal, positions) integer numbers per position
    calibration_pmf: np.ndarray,  # (n_cal, positions, universe) per-position pmf, rows sum to 1
    test_actual: np.ndarray,  # (n_test, positions) integer numbers per position
    test_pmf: np.ndarray,  # (n_test, positions, universe) per-position pmf
    *,
    alpha: float = 0.1,
) -> dict[str, object]:
    """Per-position prediction sets: coverage and set size per position."""
    if not (0.0 < alpha < 1.0):
        raise ValueError("alpha must lie in (0, 1)")
    ca = np.asarray(calibration_actual)
    cp = np.asarray(calibration_pmf)
    ta = np.asarray(test_actual)
    tp = np.asarray(test_pmf)
    if ca.ndim != 2 or cp.ndim != 3 or ta.ndim != 2 or tp.ndim != 3:
        raise ValueError("shape: actuals must be (n, positions), pmfs (n, positions, universe)")
    if ca.shape[0] != cp.shape[0] or ca.shape[1] != cp.shape[1]:
        raise ValueError("shape: calibration actual and pmf are misaligned")
    if ta.shape[0] != tp.shape[0] or ta.shape[1] != tp.shape[1]:
        raise ValueError("shape: test actual and pmf are misaligned")
    if ca.shape[1] != ta.shape[1] or cp.shape[2] != tp.shape[2]:
        raise ValueError("shape: calibration and test positions/universe differ")
    positions = ca.shape[1]
    coverage = np.empty(positions, dtype=float)
    mean_size = np.empty(positions, dtype=float)
    quantile = np.empty(positions, dtype=int)
    for p in range(positions):
        cal_ranks = _true_ranks(cp[:, p, :], ca[:, p]).astype(float)
        q, _ = _conformal_quantile(cal_ranks, alpha)
        q_p = int(q)
        test_ranks = _true_ranks(tp[:, p, :], ta[:, p])
        coverage[p] = float(np.mean(test_ranks <= q_p))
        mean_size[p] = float(q_p + 1)
        quantile[p] = q_p
    return {
        "coverage": coverage,
        "mean_size": mean_size,
        "quantile": quantile,
        "target": float(1.0 - alpha),
    }
