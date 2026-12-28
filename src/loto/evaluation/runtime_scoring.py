"""Development-only series scoring after immutable prediction persistence."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from loto.evaluation.hit_pm1 import hit_pm1_matrix, to_integer_forecast
from loto.evaluation.prediction_seal import (
    SealedPrediction,
    seal_prediction_record,
    verify_sealed_prediction,
)
from loto.evaluation.runtime_lifecycle import RuntimePrediction
from loto.evaluation.runtime_manifest import RuntimeManifest


def _vector(values: object, horizon: int) -> NDArray[np.float64]:
    raw = np.asarray(values)
    if raw.dtype.kind not in "fiu" or raw.shape != (horizon,):
        raise ValueError("invalid series shape or type")
    result = raw.astype(np.float64)
    if not np.isfinite(result).all():
        raise ValueError("nonfinite series values")
    return result


def seal_runtime_prediction(
    directory: Path,
    manifest: RuntimeManifest,
    prediction: RuntimePrediction,
) -> SealedPrediction:
    """Reuse existing OOF seal contract, binding the complete run identity."""
    if prediction.stages != (
        "DESCRIBED",
        "LOADED",
        "FITTED",
        "PREDICTED",
        "VALIDATED",
        "UNLOADED",
    ):
        raise ValueError("incomplete runtime lifecycle")
    values = _vector(prediction.values, manifest.horizon)
    return seal_prediction_record(
        directory,
        stem=manifest.run_id,
        record={
            "schema_version": "runtime-series-prediction.v1",
            "manifest_hash": manifest.manifest_hash,
            "run_id": manifest.run_id,
            "target_indexes": list(
                range(manifest.test_start, manifest.test_start + manifest.horizon)
            ),
            "prediction": values.tolist(),
            "target_actual_included": False,
        },
    )


def score_sealed_series(
    manifest: RuntimeManifest,
    sealed: SealedPrediction,
    read_actuals: Callable[[tuple[int, ...]], NDArray[np.float64]],
) -> dict[str, float]:
    """Read actuals only after verifying the fixed prediction bytes and target identity.

    The reader is trusted to return the requested development targets in order.
    This enforces call ordering, not proof that actuals were globally inaccessible.
    """
    verify_sealed_prediction(sealed)
    raw = sealed.record_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sealed.record_sha256:
        raise ValueError("prediction changed before scoring")
    record = json.loads(raw)
    indexes = tuple(range(manifest.test_start, manifest.test_start + manifest.horizon))
    if (
        record.get("schema_version") != "runtime-series-prediction.v1"
        or record.get("manifest_hash") != manifest.manifest_hash
        or record.get("run_id") != manifest.run_id
        or record.get("target_indexes") != list(indexes)
        or record.get("target_actual_included") is not False
    ):
        raise ValueError("sealed prediction identity mismatch")
    prediction = _vector(record["prediction"], manifest.horizon)
    actual = _vector(read_actuals(indexes), manifest.horizon)
    verify_sealed_prediction(sealed)
    with np.errstate(over="raise", invalid="raise"):
        error = np.abs(actual - prediction)
        mse = float(np.mean(error**2))
        result = {
            "hit_at_1": float(np.mean(hit_pm1_matrix(actual, to_integer_forecast(prediction)))),
            "mae": float(np.mean(error)),
            "mse": mse,
            "rmse": float(np.sqrt(mse)),
        }
    if not all(np.isfinite(value) for value in result.values()):
        raise ValueError("nonfinite metrics")
    return result
