"""Categorical head that starts from the exact fair-draw per-slot distribution."""

from __future__ import annotations

import numpy as np

from loto.evaluation.theory_general import position_pmf
from loto.game.geometry import geometry_for


class FairPriorCategorical:
    """``softmax(log(fair pmf) + correction)``; zero correction gives the fair pmf."""

    def __init__(self, game: str, correction: np.ndarray | None = None) -> None:
        geometry = geometry_for(game)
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
