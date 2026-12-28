"""Shared integer rule for Hit@±1 scoring (issue 480)."""

from __future__ import annotations

import numpy as np

HIT_ROUNDING = "half_up_v1"


def to_integer_forecast(values: np.ndarray) -> np.ndarray:
    """Round half up on a float copy; never half-to-even."""
    arr = np.asarray(values, dtype=float)
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError("values must be finite")
    return np.floor(arr + 0.5)


def hit_pm1_matrix(
    actual: np.ndarray,
    predicted: np.ndarray,
    *,
    tau: int = 1,
) -> np.ndarray:
    a = np.asarray(actual)
    p = np.asarray(predicted)
    if not bool(np.all(np.isfinite(a))) or not bool(np.all(np.isfinite(p))):
        raise ValueError("actual and predicted must be finite")
    if a.shape != p.shape:
        raise ValueError(f"shape mismatch: {a.shape} vs {p.shape}")
    if not bool(np.all(np.mod(p, 1) == 0)):
        raise ValueError("predicted must be integers")
    return np.abs(p - a) <= tau
