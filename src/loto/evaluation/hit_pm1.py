"""T-5001 (issue 480): one integer rule for every Hit@±1 score."""

from __future__ import annotations

import numpy as np

HIT_ROUNDING = "half_up_v1"


def to_integer_forecast(values: np.ndarray) -> np.ndarray:
    """Round half up on a float copy; no clipping, input untouched."""
    arr = np.array(values, dtype=float, copy=True)
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError("values must be finite")
    return np.floor(arr + 0.5)


def hit_pm1_matrix(actual: np.ndarray, predicted: np.ndarray, *, tau: int = 1) -> np.ndarray:
    """Boolean Hit@±tau matrix; shapes must match, predictions integral."""
    a = np.asarray(actual)
    p = np.asarray(predicted)
    if not bool(np.all(np.isfinite(a))) or not bool(np.all(np.isfinite(p))):
        raise ValueError("actual and predicted must be finite")
    if a.shape != p.shape:
        raise ValueError("shape mismatch: actual and predicted must match")
    if not bool(np.all(p == np.floor(p))):
        raise ValueError("predicted values must be integers")
    return np.abs(p - a) <= tau
