"""One-step mandatory baseline suite using the existing campaign implementation."""

from __future__ import annotations

import numpy as np
import pandas as pd

from loto.evaluation.metric_registry import REQUIRED_BASELINE_IDS
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.evaluation.unified_campaign import _baseline_prediction
from loto.game.geometry import geometry_for


def predict_required_baselines(
    manifest: RuntimeManifest,
    history: pd.DataFrame,
) -> dict[str, tuple[int, ...]]:
    """Return every mandatory baseline for one draw from a training-only matrix.

    This operates on complete game outcomes rather than independently generating
    positions, so random draws and fixed controls preserve joint geometry.
    Dataset and split provenance must be verified by the caller.
    """
    if manifest.horizon != 1 or manifest.test_start != manifest.train_end:
        raise ValueError("baseline suite requires one-step contiguous forecast")
    geometry = geometry_for(manifest.game)
    # The legacy campaign treats Bingo5 as a select game. Do not certify
    # baseline draws before the section-aware geometry and decoder are integrated.
    if manifest.game == "bingo5":
        raise ValueError("Bingo5 baseline geometry integration pending")
    columns = geometry.column_names()
    if history.columns.has_duplicates or any(c not in history for c in columns):
        raise ValueError("invalid history columns")
    if len(history) != manifest.train_end - manifest.train_start:
        raise ValueError("training slice length mismatch")
    matrix = history[columns].to_numpy()
    if matrix.dtype.kind not in "fiu" or not np.isfinite(matrix).all():
        raise ValueError("invalid training values")
    if np.any(matrix != np.trunc(matrix)):
        raise ValueError("fractional actual values")
    for row in matrix:
        geometry.validate_outcome(tuple(int(value) for value in row))
    result: dict[str, tuple[int, ...]] = {}
    for baseline_id in REQUIRED_BASELINE_IDS:
        values = _baseline_prediction(
            baseline_id,
            history[columns].copy(),
            geometry,
            seed=manifest.seed,
            target_index=manifest.test_start,
        )
        if values.shape != (geometry.positions,) or not np.isfinite(values).all():
            raise ValueError("invalid baseline prediction")
        if np.any(values != np.trunc(values)):
            raise ValueError("fractional decoded baseline")
        outcome = tuple(int(value) for value in values)
        geometry.validate_outcome(outcome)
        result[baseline_id] = outcome
    return result
