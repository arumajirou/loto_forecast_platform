"""CPU reference embeddings for a single series; no pretrained model required."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from loto.features.causal_window import _prefix
from loto.features.hash import stable_hash
from loto.features.registry import FeatureRegistry
from loto.features.spec import Availability, FeatureSpec


@dataclass(frozen=True)
class FoldWindowEncoder:
    series_id: str
    fold_id: str
    train_end: int
    window: int
    center: tuple[float, ...]
    components: tuple[tuple[float, ...], ...]
    train_hash: str

    @classmethod
    def fit(
        cls,
        values: np.ndarray,
        *,
        series_id: str,
        fold_id: str,
        train_end: int,
        window: int = 16,
        dimensions: int = 4,
    ) -> FoldWindowEncoder:
        if not series_id.strip() or not fold_id.strip():
            raise ValueError("missing series or fold identity")
        if type(window) is not int or window < 2:
            raise ValueError("invalid window")
        if type(dimensions) is not int or not 1 <= dimensions <= window:
            raise ValueError("invalid embedding dimensions")
        train = _prefix(values, train_end)
        if len(train) - window + 1 <= dimensions:
            raise ValueError("insufficient training windows")
        windows = np.lib.stride_tricks.sliding_window_view(train, window)
        center = windows.mean(axis=0)
        centered = windows - center
        if not np.isfinite(centered).all():
            raise ValueError("nonfinite centered windows")
        _, singular, basis = np.linalg.svd(centered, full_matrices=False)
        tolerance = singular[0] * max(centered.shape) * np.finfo(float).eps
        if singular[dimensions - 1] <= tolerance:
            raise ValueError("insufficient numerical rank")
        basis = basis[:dimensions].copy()
        # Fix the arbitrary sign of each singular vector.
        for row in basis:
            if row[np.argmax(np.abs(row))] < 0:
                row *= -1
        return cls(
            series_id,
            fold_id,
            train_end,
            window,
            tuple(center.tolist()),
            tuple(tuple(row) for row in basis.tolist()),
            stable_hash(train.tolist()),
        )

    @property
    def revision(self) -> str:
        return stable_hash(
            {
                "algorithm": "window-pca-v1",
                "series": self.series_id,
                "fold": self.fold_id,
                "train_end": self.train_end,
                "window": self.window,
                "center": self.center,
                "components": self.components,
                "train_hash": self.train_hash,
            }
        )

    def encode(
        self,
        values: np.ndarray,
        *,
        series_id: str,
        fold_id: str,
        target_index: int,
    ) -> np.ndarray:
        if (series_id, fold_id) != (self.series_id, self.fold_id):
            raise ValueError("series or fold mismatch")
        if target_index < self.train_end:
            raise ValueError("target precedes encoder training cutoff")
        prefix = _prefix(values, target_index)
        if stable_hash(prefix[: self.train_end].tolist()) != self.train_hash:
            raise ValueError("training prefix changed")
        result = np.asarray(self.components) @ (prefix[-self.window :] - self.center)
        if result.shape != (len(self.components),) or not np.isfinite(result).all():
            raise ValueError("invalid embedding")
        return result

    def register(self, registry: FeatureRegistry) -> None:
        for i in range(len(self.components)):
            registry.register(
                FeatureSpec(
                    f"y_pca_{i}",
                    "float64",
                    Availability.HISTORICAL,
                    "window_pca",
                    version=self.revision,
                    fit_required=True,
                    available_at_rule="fold_train_only_and_strictly_before_target",
                )
            )


def calendar_embedding(
    target: pd.Timestamp, *, origin: pd.Timestamp, schedule_available_at: pd.Timestamp
) -> dict[str, float]:
    """Encode a supplied, preannounced target date in Japan local calendar time."""
    for stamp in (target, origin, schedule_available_at):
        if not isinstance(stamp, pd.Timestamp) or pd.isna(stamp) or stamp.tzinfo is None:
            raise ValueError("calendar timestamps must be timezone-aware")
    if schedule_available_at > origin or target <= origin:
        raise ValueError("target schedule not known at forecast origin")
    local = target.tz_convert("Asia/Tokyo")
    phases = {
        "weekday": local.dayofweek / 7,
        "month": (local.month - 1) / 12,
        "year_day": (local.dayofyear - 1) / (366 if local.is_leap_year else 365),
    }
    return {
        f"ds_{name}_{kind}": float(fn(2 * np.pi * phase))
        for name, phase in phases.items()
        for kind, fn in (("sin", np.sin), ("cos", np.cos))
    }


def register_calendar(registry: FeatureRegistry) -> None:
    for name in ("weekday", "month", "year_day"):
        for kind in ("sin", "cos"):
            registry.register(
                FeatureSpec(
                    f"ds_{name}_{kind}",
                    "float64",
                    Availability.FUTURE_KNOWN,
                    "japan_calendar",
                    version="calendar-cyclic-v1",
                    available_at_rule="schedule_available_at_le_origin",
                )
            )
