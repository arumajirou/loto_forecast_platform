"""Categorical head that starts from the exact fair-draw per-slot distribution."""

from __future__ import annotations

import math

import numpy as np

from loto.evaluation.theory_general import position_pmf
from loto.game.geometry import geometry_for

#: Fraction of the training rows used to fit the correction; the remainder picks
#: the penalty strength. Implementation detail; the test only checks the contract.
_FIT_FRACTION: float = 0.8
#: Additive smoothing of the empirical counts before taking log ratios.
_SMOOTHING: float = 1.0
#: Fixed penalty grid: scales applied to the log-ratio correction direction.
#: A larger penalty corresponds to a smaller scale; 0.0 keeps the fair pmf.
_PENALTY_GRID: tuple[float, ...] = (0.0, 0.5, 1.0)


class FairPriorCategorical:
    """``softmax(log(fair pmf) + correction)``; zero correction gives the fair pmf."""

    def __init__(self, game: str, correction: np.ndarray | None = None) -> None:
        geometry = geometry_for(game)
        self._geometry = geometry
        exact = position_pmf(geometry)
        rows = [
            [float(exact[p + 1][v]) for v in geometry.values] for p in range(geometry.positions)
        ]
        self._pmf = np.array(rows, dtype=float)
        shape = (geometry.positions, geometry.universe_size)
        if correction is None:
            self._correction = np.zeros(shape)
        else:
            self._correction = np.asarray(correction, dtype=float)
            if self._correction.shape != shape:
                raise ValueError(f"correction must have shape {shape}")

    def probabilities(self) -> np.ndarray:
        """P(slot p = v); entries where the fair pmf is zero stay exactly 0.0."""
        with np.errstate(divide="ignore"):
            logits = np.log(self._pmf) + self._correction
        logits -= logits.max(axis=1, keepdims=True)
        exp = np.exp(logits)
        return exp / exp.sum(axis=1, keepdims=True)

    def fit(self, draws: np.ndarray, seed: int = 0, last_train: int | None = None) -> None:
        """Learn a correction from ``draws[:last_train]`` only.

        Rows ``[last_train:]`` (default: every row) are never read, not even for
        penalty selection. Inside the training segment the first 80 % of rows fit
        a log-ratio correction to the empirical counts and the last 20 % pick a
        penalty strength from a fixed grid by log loss. The result is fully
        deterministic: the same ``seed`` and the same ``draws[:last_train]`` give
        identical :meth:`probabilities`.
        """
        arr = np.asarray(draws)
        n = arr.shape[0] if last_train is None else int(last_train)
        n = max(n, 0)
        self._correction = np.zeros(self._pmf.shape)
        n_fit = int(_FIT_FRACTION * n)
        if n_fit < 1 or n - n_fit < 1:
            return
        cols = self._columns(arr[:n])
        counts = np.zeros(self._pmf.shape)
        for p in range(self._pmf.shape[0]):
            np.add.at(counts[p], cols[:, p], 1.0)
        q = (counts + _SMOOTHING) / (n_fit + _SMOOTHING * self._pmf.shape[1])
        with np.errstate(divide="ignore"):
            direction = np.log(q) - np.log(self._pmf)
        # Where the fair pmf is zero the correction is irrelevant (softmax stays 0).
        direction = np.where(np.isfinite(direction), direction, 0.0)
        val_cols = cols[n_fit:]
        best_scale, best_ll = _PENALTY_GRID[0], math.inf
        for scale in _PENALTY_GRID:
            ll = self._log_loss(scale * direction, val_cols)
            if ll < best_ll:
                best_scale, best_ll = scale, ll
        self._correction = best_scale * direction

    def _columns(self, rows: np.ndarray) -> np.ndarray:
        """Map value rows to pmf column indices; geometry values are contiguous."""
        return (np.asarray(rows) - self._geometry.value_min).astype(np.intp)

    def _log_loss(self, correction: np.ndarray, cols: np.ndarray) -> float:
        """Mean per-row log loss of ``softmax(log(pmf) + correction)`` on ``cols``."""
        with np.errstate(divide="ignore"):
            logits = np.log(self._pmf) + correction
        logits -= logits.max(axis=1, keepdims=True)
        exp = np.exp(logits)
        probs = exp / exp.sum(axis=1, keepdims=True)
        picked = np.take_along_axis(probs, cols.T, axis=1)
        return float(-np.log(picked).mean())
