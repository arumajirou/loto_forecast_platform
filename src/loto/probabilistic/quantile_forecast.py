"""T-5031 (issue #483): QuantileForecast is a frozen, fully validated record."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from loto.probabilistic.pmf import InvalidProbability

_REVISION_40_HEX = re.compile(r"\A[0-9a-fA-F]{40}\Z")


@dataclass(frozen=True)
class QuantileForecast:
    game: str
    quantiles: np.ndarray  # (P, Q), fractional
    levels: tuple[float, ...]
    model_id: str
    revision: str  # 40 hex chars
    inference_settings: Mapping[str, object]

    def __post_init__(self) -> None:
        quantiles = np.asarray(self.quantiles, dtype=float)
        if quantiles.ndim != 2 or quantiles.shape[1] != len(self.levels):
            raise InvalidProbability(
                f"expected quantiles (P, {len(self.levels)}), got shape {quantiles.shape}"
            )
        if not np.isfinite(quantiles).all():
            raise InvalidProbability("quantiles must be finite")
        if np.any(np.diff(quantiles, axis=1) < 0.0):
            raise InvalidProbability("quantiles decrease along the level axis")
        if not _REVISION_40_HEX.match(self.revision):
            raise InvalidProbability("revision must be exactly 40 hexadecimal characters")
        object.__setattr__(self, "quantiles", quantiles)
