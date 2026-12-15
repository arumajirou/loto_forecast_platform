"""Paired single-series feature ablation scoring under a common frozen protocol."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class AblationArm:
    name: str
    protocol_hash: str
    model_revision: str
    feature_names: tuple[str, ...]
    # Each key is (fold_id, seed, target_id) in the same order as predictions.
    keys: tuple[tuple[str, int, str], ...]
    predictions: tuple[float, ...]


def compare_ablation(
    baseline: AblationArm,
    candidate: AblationArm,
    *,
    actuals: tuple[float, ...],
) -> dict[str, float]:
    if not baseline.keys or len(set(baseline.keys)) != len(baseline.keys):
        raise ValueError("empty or duplicate evaluation keys")
    if baseline.keys != candidate.keys:
        raise ValueError("ablation evaluation keys differ")
    if not baseline.protocol_hash or baseline.protocol_hash != candidate.protocol_hash:
        raise ValueError("ablation protocol mismatch")
    if not baseline.model_revision or baseline.model_revision != candidate.model_revision:
        raise ValueError("ablation model revision mismatch")
    if not baseline.name or not candidate.name or baseline.name == candidate.name:
        raise ValueError("ablation arm identity mismatch")
    if set(baseline.feature_names) == set(candidate.feature_names):
        raise ValueError("ablation feature sets must differ")
    arrays = [
        np.asarray(v, dtype=float) for v in (actuals, baseline.predictions, candidate.predictions)
    ]
    if any(a.shape != (len(baseline.keys),) or not np.isfinite(a).all() for a in arrays):
        raise ValueError("invalid paired observations or predictions")
    actual, base, trial = arrays
    result: dict[str, float] = {}
    with np.errstate(over="raise", invalid="raise"):
        for name, prediction in (("baseline", base), ("candidate", trial)):
            error = np.abs(actual - prediction)
            mse = float(np.mean(error**2))
            result.update(
                {
                    f"{name}_hit_at_1": float(np.mean(error <= 1)),
                    f"{name}_mae": float(error.mean()),
                    f"{name}_mse": mse,
                    f"{name}_rmse": float(np.sqrt(mse)),
                }
            )
    for metric in ("hit_at_1", "mae", "mse", "rmse"):
        result[f"delta_{metric}"] = result[f"candidate_{metric}"] - result[f"baseline_{metric}"]
    return result
