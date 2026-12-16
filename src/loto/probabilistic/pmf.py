"""Explicit probability tensor contracts; no implicit uniform fallback."""

from __future__ import annotations

from typing import Literal

import numpy as np

ProbabilityKind = Literal["weights", "pmf", "logits", "inclusion"]


class InvalidProbability(ValueError):
    """Invalid predictive input, before any averaging or decoding."""


def validate_mass(
    values: np.ndarray,
    *,
    kind: ProbabilityKind = "weights",
    rank: int = 2,
    classes: int | None = None,
    positions: int | None = None,
) -> np.ndarray:
    raw = np.asarray(values)
    if raw.dtype.kind not in "fiu":
        raise InvalidProbability("probability input must be real numeric")
    with np.errstate(over="ignore", invalid="ignore"):
        array = raw.astype(np.float64)
    if array.ndim != rank or any(size == 0 for size in array.shape):
        raise InvalidProbability("invalid probability shape")
    if array.shape[-1] < 2 or (classes is not None and array.shape[-1] != classes):
        raise InvalidProbability("invalid class count")
    if positions is not None and (rank < 2 or array.shape[-2] != positions):
        raise InvalidProbability("invalid position count")
    if not np.isfinite(array).all():
        raise InvalidProbability("probability input must be finite")
    if kind == "inclusion":
        raise InvalidProbability("inclusion probabilities are not positional PMFs")
    if kind == "logits":
        with np.errstate(over="ignore", under="ignore"):
            array = np.exp(array - array.max(axis=-1, keepdims=True))
    elif kind not in {"weights", "pmf"}:
        raise InvalidProbability("unknown probability input kind")
    if np.any(array < 0):
        raise InvalidProbability("negative probability mass (must be non-negative)")
    with np.errstate(over="ignore", invalid="ignore"):
        total = array.sum(axis=-1, keepdims=True)
    if not np.isfinite(total).all() or np.any(total <= 0):
        raise InvalidProbability("probability mass must have positive finite sum")
    if kind == "pmf" and not np.allclose(total, 1.0, rtol=0.0, atol=1e-8):
        raise InvalidProbability("PMF rows must sum to one")
    return array / total
