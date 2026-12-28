"""Sequential development-only, paired one-step evaluation.

The caller supplies trusted chronological training slices and an actual reader.
This is an orchestration contract, not independent data-access attestation.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from loto.evaluation.hit_pm1 import hit_pm1_matrix, to_integer_forecast
from loto.evaluation.metric_registry import REQUIRED_BASELINE_IDS
from loto.evaluation.prediction_seal import (
    seal_prediction_record,
    verify_sealed_prediction,
    write_json_once,
)
from loto.evaluation.protocol_v2 import canonical_sha256
from loto.evaluation.runtime_baselines import predict_required_baselines
from loto.evaluation.runtime_lifecycle import SeriesRuntime, execute_series
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.evaluation.runtime_scoring import score_sealed_series, seal_runtime_prediction
from loto.game.geometry import geometry_for


@dataclass(frozen=True)
class PairedStep:
    manifest: RuntimeManifest
    history: pd.DataFrame


def evaluate_paired_oof(
    steps: Sequence[PairedStep],
    directory: Path,
    build: Callable[[RuntimeManifest], SeriesRuntime],
    read_actual: Callable[[RuntimeManifest], int],
) -> dict[str, Any]:
    """Evaluate one series and all seven controls at identical target indexes.

    Every candidate and baseline prediction is sealed before the actual callback.
    Failed steps abort the run; no partial result is promoted.
    """
    if not steps:
        raise ValueError("empty OOF inventory")
    first = steps[0].manifest
    identity_fields = (
        "game",
        "series_id",
        "model_id",
        "model_revision",
        "dataset",
        "protocol_hash",
        "feature_hash",
        "environment_hash",
        "parameter_hash",
        "git_commit",
        "mode",
        "development_rows",
        "device",
        "seed",
    )
    previous = -1
    run_ids: set[str] = set()
    fold_histories: dict[int, tuple[int, ...]] = {}
    columns = geometry_for(first.game).column_names()
    for step in steps:
        m = step.manifest
        if any(getattr(m, key) != getattr(first, key) for key in identity_fields):
            raise ValueError("inconsistent OOF identity")
        if m.horizon != 1 or m.train_end != m.test_start or m.test_start <= previous:
            raise ValueError("OOF targets must be contiguous-origin, unique and increasing")
        if m.mode != "univariate" or m.device != "cpu":
            raise ValueError("only CPU univariate route is connected")
        if m.run_id in run_ids:
            raise ValueError("duplicate OOF run identity")
        run_ids.add(m.run_id)
        if step.history.columns.has_duplicates or any(c not in step.history for c in columns):
            raise ValueError("invalid history columns")
        matrix = step.history[columns].to_numpy()
        if matrix.shape != (m.train_end - m.train_start, len(columns)):
            raise ValueError("training slice shape mismatch")
        if (
            matrix.dtype.kind not in "fiu"
            or not np.isfinite(matrix).all()
            or np.any(matrix != np.trunc(matrix))
        ):
            raise ValueError("invalid training history values")
        for index, row in enumerate(matrix, start=m.train_start):
            outcome = tuple(int(v) for v in row)
            geometry_for(m.game).validate_outcome(outcome)
            if index in fold_histories and fold_histories[index] != outcome:
                raise ValueError("inconsistent overlapping training history")
            fold_histories[index] = outcome
        previous = m.test_start
    columns = geometry_for(first.game).column_names()
    if first.series_id not in columns:
        raise ValueError("series is not in game geometry")
    slot = columns.index(first.series_id)
    rows: list[dict[str, Any]] = []
    baseline_hits: list[dict[str, float]] = []
    inventory_hash = canonical_sha256([step.manifest.manifest_hash for step in steps])
    summary_path = directory / f"{inventory_hash}.oof-summary.json"
    if summary_path.exists():
        raise FileExistsError(summary_path)
    for step in steps:
        m = step.manifest
        controls = predict_required_baselines(m, step.history)
        prediction = execute_series(
            m,
            build(m),
            step.history[m.series_id].to_numpy(dtype=np.float64),
        )
        sealed = seal_runtime_prediction(directory, m, prediction)
        control_seals = {
            key: seal_prediction_record(
                directory,
                stem=f"{m.run_id}-{key}",
                record={
                    "manifest_hash": m.manifest_hash,
                    "baseline_id": key,
                    "target_index": m.test_start,
                    "prediction": [values[slot]],
                    "target_actual_included": False,
                },
            )
            for key, values in controls.items()
        }
        verify_sealed_prediction(sealed)
        for item in control_seals.values():
            verify_sealed_prediction(item)
        actual = read_actual(m)
        if type(actual) is not int:
            raise ValueError("actual must be an integer")
        geometry = geometry_for(m.game)
        if not geometry.value_min <= actual <= geometry.value_max:
            raise ValueError("actual outside game range")

        def read_scoring_actuals(_: tuple[int, ...], value: int = actual) -> NDArray[np.float64]:
            return np.array([value], dtype=np.float64)

        metrics = score_sealed_series(m, sealed, read_scoring_actuals)
        baseline_errors = {}
        baseline_hit: dict[str, float] = {}
        for key in REQUIRED_BASELINE_IDS:
            verify_sealed_prediction(control_seals[key])
            baseline_errors[key] = abs(actual - controls[key][slot])
            rounded = to_integer_forecast(np.array([controls[key][slot]], dtype=np.float64))
            baseline_hit[key] = float(
                hit_pm1_matrix(np.array([actual], dtype=np.float64), rounded)[0]
            )
        baseline_hits.append(baseline_hit)
        rows.append(
            {
                "run_id": m.run_id,
                "fold_id": m.fold_id,
                "target_index": m.test_start,
                "manifest_hash": m.manifest_hash,
                "prediction_sha256": sealed.record_sha256,
                "history_sha256": canonical_sha256(step.history[columns].to_numpy().tolist()),
                "baseline_sha256": {k: v.record_sha256 for k, v in control_seals.items()},
                "metrics": metrics,
                "baseline_errors": baseline_errors,
            }
        )

    def aggregate(errors: list[float], hits: list[float]) -> dict[str, float]:
        e = np.asarray(errors, dtype=float)
        return {
            "hit_at_1": float(np.mean(hits)),
            "mae": float(np.mean(e)),
            "mse": float(np.mean(e**2)),
            "rmse": float(np.sqrt(np.mean(e**2))),
        }

    model_metrics = aggregate(
        [row["metrics"]["mae"] for row in rows],
        [float(row["metrics"]["hit_at_1"]) for row in rows],
    )
    baseline_metrics = {
        key: aggregate(
            [row["baseline_errors"][key] for row in rows],
            [hits[key] for hits in baseline_hits],
        )
        for key in REQUIRED_BASELINE_IDS
    }
    summary = {
        "schema_version": "paired-series-oof.v1",
        "inventory_hash": inventory_hash,
        "scope": "development_single_series_single_seed",
        "series_id": first.series_id,
        "seed": first.seed,
        "rows": rows,
        "metrics": model_metrics,
        "baselines": baseline_metrics,
        "hit_at_1_delta": {
            key: model_metrics["hit_at_1"] - value["hit_at_1"]
            for key, value in baseline_metrics.items()
        },
        "formal_acceptance": False,
    }
    digest = write_json_once(summary_path, summary)
    return {**summary, "summary_path": str(summary_path), "summary_sha256": digest}
