"""Single-series causal feature extraction with explicit positional fold bounds."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from loto.features.hash import stable_hash
from loto.features.registry import FeatureRegistry
from loto.features.spec import Availability, FeatureSpec


def _prefix(values: np.ndarray, stop: int) -> np.ndarray:
    raw = np.asarray(values)
    if raw.ndim != 1 or raw.dtype.kind not in "fiu":
        raise ValueError("expected one real numeric series")
    if type(stop) is not int or not 1 <= stop <= len(raw):
        raise ValueError("invalid exclusive cutoff")
    prefix = raw[:stop].astype(float)
    if not np.isfinite(prefix).all():
        raise ValueError("nonfinite historical input")
    return prefix


@dataclass(frozen=True)
class WindowFeatureConfig:
    window: int = 16
    lags: tuple[int, ...] = (1, 2, 3)
    fft_bins: int = 3

    def __post_init__(self) -> None:
        if type(self.window) is not int or self.window < 2:
            raise ValueError("window must be an integer >= 2")
        if not self.lags or any(
            type(lag) is not int or not 1 <= lag <= self.window for lag in self.lags
        ):
            raise ValueError("invalid lags")
        if len(set(self.lags)) != len(self.lags):
            raise ValueError("duplicate lags")
        if type(self.fft_bins) is not int or not 1 <= self.fft_bins <= self.window // 2:
            raise ValueError("invalid FFT bin count")

    def names(self) -> tuple[str, ...]:
        return (
            *(f"lag_{lag}" for lag in self.lags),
            "rolling_mean",
            "rolling_std",
            "rolling_min",
            "rolling_max",
            "last_frequency",
            "empirical_entropy",
            "haar_detail_energy",
            *(f"fft_power_{index}" for index in range(1, self.fft_bins + 1)),
        )

    def register(self, registry: FeatureRegistry) -> None:
        revision = stable_hash(
            {
                "algorithm": "causal-window-v1",
                "window": self.window,
                "lags": self.lags,
                "fft_bins": self.fft_bins,
            }
        )
        for name in self.names():
            registry.register(
                FeatureSpec(
                    name,
                    "float64",
                    Availability.HISTORICAL,
                    "causal_window",
                    version=revision,
                    available_at_rule="strictly_before_target_index",
                )
            )

    def extract(self, values: np.ndarray, *, target_index: int) -> dict[str, float]:
        """Use only observations strictly before the target, never pad short history."""
        prefix = _prefix(values, target_index)
        if len(prefix) < self.window:
            raise ValueError("insufficient causal history")
        window = prefix[-self.window :]
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            mean = float(window.mean())
            centered = window - mean
            _, counts = np.unique(window, return_counts=True)
            frequencies = counts / self.window
            power = np.abs(np.fft.rfft(centered) / self.window) ** 2
            pairs = window[: 2 * (self.window // 2)].reshape(-1, 2)
            detail = (pairs[:, 0] - pairs[:, 1]) / np.sqrt(2.0)
            result = {
                **{f"lag_{lag}": float(window[-lag]) for lag in self.lags},
                "rolling_mean": mean,
                "rolling_std": float(window.std()),
                "rolling_min": float(window.min()),
                "rolling_max": float(window.max()),
                "last_frequency": float(np.mean(window == window[-1])),
                "empirical_entropy": float(-np.sum(frequencies * np.log2(frequencies))),
                "haar_detail_energy": float(np.mean(detail**2)),
                **{f"fft_power_{i}": float(power[i]) for i in range(1, self.fft_bins + 1)},
            }
        if not np.isfinite(list(result.values())).all():
            raise ValueError("nonfinite extracted features")
        return result


@dataclass(frozen=True)
class FoldScaler:
    """Fit only on an explicitly bounded training prefix of one series."""

    fold_id: str
    train_end: int
    mean: float
    scale: float
    train_hash: str

    @classmethod
    def fit(cls, values: np.ndarray, *, fold_id: str, train_end: int) -> FoldScaler:
        if not fold_id.strip():
            raise ValueError("missing fold identity")
        train = _prefix(values, train_end)
        with np.errstate(over="raise", invalid="raise"):
            mean, scale = float(train.mean()), float(train.std())
        if not np.isfinite([mean, scale]).all():
            raise ValueError("nonfinite scaler")
        return cls(
            fold_id, train_end, mean, scale if scale > 0 else 1.0, stable_hash(train.tolist())
        )

    def transform(self, values: np.ndarray, *, fold_id: str, target_index: int) -> np.ndarray:
        if fold_id != self.fold_id or target_index < self.train_end:
            raise ValueError("scaler fold or cutoff mismatch")
        prefix = _prefix(values, target_index)
        if stable_hash(prefix[: self.train_end].tolist()) != self.train_hash:
            raise ValueError("training prefix changed")
        with np.errstate(over="raise", invalid="raise"):
            result = (prefix - self.mean) / self.scale
        if not np.isfinite(result).all():
            raise ValueError("nonfinite scaled history")
        return result
