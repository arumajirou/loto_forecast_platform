"""Point-in-time consumption of sealed, single-series OOF predictions.

Timestamps and externally registered digests must originate from trusted
evaluation evidence. This module does not attest the producer's training run.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import pandas as pd

from loto.features.hash import stable_hash


def _aware(value: pd.Timestamp) -> None:
    if not isinstance(value, pd.Timestamp) or pd.isna(value) or value.tzinfo is None:
        raise ValueError("timezone-aware timestamp required")


@dataclass(frozen=True)
class OOFRecord:
    series_id: tuple[str, str, str]
    model_id: str
    model_revision: str
    fold_id: str
    seed: int
    protocol_hash: str
    train_end: pd.Timestamp
    origin: pd.Timestamp
    target: pd.Timestamp
    available_at: pd.Timestamp
    prediction: float

    def __post_init__(self) -> None:
        if len(self.series_id) != 3 or not all(
            isinstance(v, str) and v.strip() for v in self.series_id
        ):
            raise ValueError("invalid full series identity")
        if not self.model_id.strip() or not self.fold_id.strip():
            raise ValueError("missing OOF identity")
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.model_revision):
            raise ValueError("unpinned model revision")
        if not re.fullmatch(r"[0-9a-f]{64}", self.protocol_hash):
            raise ValueError("invalid protocol hash")
        if type(self.seed) is not int:
            raise ValueError("invalid seed")
        for stamp in (self.train_end, self.origin, self.target, self.available_at):
            _aware(stamp)
        if not self.train_end <= self.origin <= self.available_at < self.target:
            raise ValueError("OOF chronology violation")
        if isinstance(self.prediction, bool) or not math.isfinite(self.prediction):
            raise ValueError("nonfinite or invalid prediction")

    @property
    def digest(self) -> str:
        return stable_hash(
            {
                "series_id": self.series_id,
                "model_id": self.model_id,
                "model_revision": self.model_revision,
                "fold_id": self.fold_id,
                "seed": self.seed,
                "protocol_hash": self.protocol_hash,
                "train_end": self.train_end.tz_convert("UTC").isoformat(),
                "origin": self.origin.tz_convert("UTC").isoformat(),
                "target": self.target.tz_convert("UTC").isoformat(),
                "available_at": self.available_at.tz_convert("UTC").isoformat(),
                "prediction": float(self.prediction),
            }
        )


@dataclass(frozen=True)
class ActualRecord:
    series_id: tuple[str, str, str]
    target: pd.Timestamp
    available_at: pd.Timestamp
    value: float

    def __post_init__(self) -> None:
        _aware(self.target)
        _aware(self.available_at)
        if self.available_at < self.target:
            raise ValueError("actual published before target")
        if isinstance(self.value, bool) or not math.isfinite(self.value):
            raise ValueError("invalid actual")


class OOFeatureRegistry:
    def __init__(self) -> None:
        self._records: dict[tuple, OOFRecord] = {}

    def register(self, record: OOFRecord, *, expected_digest: str) -> None:
        if record.digest != expected_digest:
            raise ValueError("prediction seal mismatch")
        key = (
            record.series_id,
            record.model_id,
            record.model_revision,
            record.protocol_hash,
            record.seed,
            record.target,
        )
        if key in self._records:
            raise ValueError("duplicate OOF prediction identity")
        self._records[key] = record

    def latest(
        self,
        *,
        series_id: tuple[str, str, str],
        model_id: str,
        model_revision: str,
        protocol_hash: str,
        seed: int,
        origin: pd.Timestamp,
    ) -> OOFRecord:
        _aware(origin)
        eligible = [
            record
            for record in self._records.values()
            if (
                record.series_id,
                record.model_id,
                record.model_revision,
                record.protocol_hash,
                record.seed,
            )
            == (series_id, model_id, model_revision, protocol_hash, seed)
            and record.target < origin
            and record.available_at <= origin
        ]
        if not eligible:
            raise ValueError("no eligible historical OOF prediction")
        return max(eligible, key=lambda record: record.target)


def residual_feature(
    prediction: OOFRecord,
    actual: ActualRecord,
    *,
    origin: pd.Timestamp,
    expected_digest: str,
) -> float:
    _aware(origin)
    if prediction.digest != expected_digest:
        raise ValueError("prediction seal mismatch")
    if (prediction.series_id, prediction.target) != (actual.series_id, actual.target):
        raise ValueError("actual/prediction identity mismatch")
    if prediction.target >= origin or max(prediction.available_at, actual.available_at) > origin:
        raise ValueError("residual not available at origin")
    result = float(actual.value - prediction.prediction)
    if not math.isfinite(result):
        raise ValueError("nonfinite residual")
    return result
