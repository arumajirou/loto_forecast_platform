"""Unified development-only evaluation across the broad model catalog and every game.

The campaign is deliberately fail-visible: every requested catalog x game combination
produces exactly one result row. Unsupported, unavailable and non-routable combinations are
retained instead of disappearing from a leaderboard.

Predictions are written and SHA-256 sealed before target actuals are read by the scoring
stage. Holdout and Prospective rows are never evaluated by this module.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, field_validator

from loto.evaluation.accuracy_v2 import (
    BOOTSTRAP_CONFIDENCE_LEVEL,
    BOOTSTRAP_REPETITIONS,
    BOOTSTRAP_SEED,
    assert_not_historical_evaluation_source,
    assess_development_improvement,
    direct_utility_diagnostics,
    historical_prior_policy,
    not_applicable_utility_diagnostics,
    paired_abc_draw_statistics,
    position_heterogeneity_policy,
    summarize_position_values,
)
from loto.evaluation.feature_factory import (
    compute_slot_features,
    feature_identities_payload,
    feature_manifest_sha256,
)
from loto.evaluation.metric_registry import (
    REQUIRED_BASELINE_IDS,
    REQUIRED_POINT_METRICS,
    MetricDirection,
    metric_definition,
)
from loto.evaluation.metrics_general import positional_metrics
from loto.evaluation.protocol_v2 import (
    BaselineManifest,
    EvaluationProtocolV2,
    GameGeometryIdentity,
    IdentityRef,
    MetricManifest,
    ResourceBudget,
    canonical_json_bytes,
    canonical_sha256,
    write_protocol_artifact,
)
from loto.evaluation.seed_summary import SeedMetricValue, summarize_seed_metric
from loto.evaluation.splits import rolling_folds, split_development_holdout
from loto.evaluation.theory_general import theoretical_bounds
from loto.game.geometry import GameGeometry, geometry_for, known_games
from loto.models.catalog import ModelSpec, get_model_spec
from loto.models.catalog_full import ModelEntry, build_catalog
from loto.models.factory import RuntimeModel
from loto.models.workers import PositionSeriesWorker
from loto.probabilistic.decoder import (
    DecodeObjective,
    decode_digit_distribution,
    decode_select_distribution,
)

CAMPAIGN_SCHEMA_VERSION = "1.1.0"
ADAPTER_IDENTITY = "unified-slot-candidate-and-position-worker-v1"
POST_PROCESSING_IDENTITY = "explicit-decoder-routing-v2"

Status = Literal[
    "SUCCEEDED",
    "PARTIAL_SEEDS",
    "FAILED",
    "UNAVAILABLE",
    "NOT_ROUTABLE",
    "UNSUPPORTED_GAME",
    "NON_STANDALONE_METHOD",
    "BASELINE_CONTROL",
]


class UnifiedCampaignConfig(BaseModel):
    """Result-affecting configuration for one all-model/all-game campaign."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    output_dir: Path
    git_commit: str
    games: tuple[str, ...] = tuple(known_games())
    model_ids: tuple[str, ...] | None = None
    seeds: tuple[int, ...] = (42, 1729, 20260730)
    folds: int = Field(default=5, ge=1)
    test_size: int = Field(default=20, ge=1)
    min_train_size: int = Field(default=100, ge=2)
    holdout_size: int = Field(default=50, ge=0)
    gap: int = Field(default=0, ge=0)
    tau: Literal[1] = 1
    target_mode: Literal["exact_match", "within_tau"] = "exact_match"
    # The factory is frozen.  This legacy-shaped field is retained only so callers cannot
    # silently vary a non-existent outer-OOF feature selection step.
    feature_windows: tuple[int, ...] = (5, 10, 20)
    feature_selection_scope: Literal["frozen_all_groups", "inner_train_oof_only"] = (
        "frozen_all_groups"
    )
    development_evidence_source_ids: tuple[str, ...] = ()
    hypothesis_prior_source_ids: tuple[str, ...] = ()
    comparison_arms: tuple[str, str, str] | None = None
    device: Literal["auto", "cpu", "cuda"] = "auto"
    precision: Literal["32", "16-mixed", "bf16-mixed"] = "32"
    max_trials: int = Field(default=10, ge=1)
    parallel_trials: int = Field(default=1, ge=1)
    wall_time_seconds: int = Field(default=1800, ge=1)
    max_steps: int = Field(default=50, ge=1)
    cpu_count: int = Field(default_factory=lambda: max(int(os.cpu_count() or 1), 1), ge=1)
    gpu_count: int = Field(default=0, ge=0)
    gpu_memory_bytes: int = Field(default=0, ge=0)
    code_hash: str | None = None

    @field_validator("games")
    @classmethod
    def validate_games(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        known = set(known_games())
        if not value or len(set(value)) != len(value):
            raise ValueError("games must be non-empty and unique")
        unknown = sorted(set(value).difference(known))
        if unknown:
            raise ValueError(f"unknown games: {unknown}")
        return value

    @field_validator("seeds")
    @classmethod
    def validate_seeds(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not value or len(set(value)) != len(value):
            raise ValueError("seeds must be non-empty and unique")
        if tuple(sorted(value)) != value:
            raise ValueError("seeds must be sorted for protocol identity")
        return value

    @field_validator("git_commit")
    @classmethod
    def validate_git_commit(cls, value: str) -> str:
        if len(value) != 40 or any(ch not in "0123456789abcdef" for ch in value):
            raise ValueError("git_commit must be a lowercase 40-character SHA")
        return value

    @field_validator("feature_windows")
    @classmethod
    def validate_frozen_feature_windows(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if value != (5, 10, 20):
            raise ValueError(
                "Accuracy-v2 feature windows are frozen; outer-OOF feature subset selection "
                "is forbidden"
            )
        return value

    @field_validator("comparison_arms")
    @classmethod
    def validate_comparison_arms(
        cls,
        value: tuple[str, str, str] | None,
    ) -> tuple[str, str, str] | None:
        if value is None:
            return value
        if any(not item.strip() for item in value) or len(set(value)) != 3:
            raise ValueError("comparison_arms must contain three distinct non-empty candidate IDs")
        return value


@dataclass(frozen=True, slots=True)
class PreparedGame:
    geometry: GameGeometry
    development: pd.DataFrame
    holdout_rows: int
    folds: tuple[Any, ...]
    protocol: EvaluationProtocolV2


class _NotRoutable(RuntimeError):
    pass


class _UnsupportedGame(RuntimeError):
    pass


def _sha_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _resolved_code_hash(config: UnifiedCampaignConfig) -> str:
    if config.code_hash is not None:
        if len(config.code_hash) != 64 or any(
            ch not in "0123456789abcdef" for ch in config.code_hash
        ):
            raise ValueError("code_hash must be a lowercase 64-character SHA-256")
        return config.code_hash
    return _sha_text(f"{config.git_commit}:{ADAPTER_IDENTITY}:{POST_PROCESSING_IDENTITY}")


def _normalise_development(frame: pd.DataFrame, geometry: GameGeometry) -> pd.DataFrame:
    """Validate only the development slice and bind it to draw-step time."""

    data = frame.copy().reset_index(drop=True)
    columns = geometry.column_names()
    missing = [column for column in columns if column not in data.columns]
    if missing:
        raise ValueError(f"{geometry.key}: missing target columns: {missing}")
    if "draw_no" not in data.columns:
        data.insert(0, "draw_no", np.arange(1, len(data) + 1, dtype=int))
    draw_no = pd.to_numeric(data["draw_no"], errors="raise").astype(int)
    if draw_no.duplicated().any():
        raise ValueError(f"{geometry.key}: duplicate draw_no values")
    if not draw_no.is_monotonic_increasing:
        raise ValueError(f"{geometry.key}: draw_no must be strictly chronological")
    data["draw_no"] = draw_no

    # A common draw-step clock prevents calendar frequency differences from becoming a
    # hidden model advantage. Existing workers expecting dates receive one 7-day step per draw.
    data["draw_date"] = pd.Timestamp("2000-01-02") + pd.to_timedelta(
        np.arange(len(data), dtype=int) * 7, unit="D"
    )
    for column in columns:
        data[column] = pd.to_numeric(data[column], errors="raise")
        if not np.isfinite(data[column].to_numpy(dtype=float)).all():
            raise ValueError(f"{geometry.key}: non-finite target values in {column}")
    for row in data[columns].itertuples(index=False, name=None):
        geometry.validate_outcome(tuple(int(value) for value in row))
    return data


def _split_payload(folds: Sequence[Any], *, holdout_rows: int) -> dict[str, Any]:
    return {
        "holdout_rows": holdout_rows,
        "folds": [
            {
                "fold_id": fold.fold_id,
                "train_start": fold.train_start,
                "train_end": fold.train_end,
                "test_start": fold.test_start,
                "test_end": fold.test_end,
            }
            for fold in folds
        ],
    }


def _prepare_game(
    game: str,
    frame: pd.DataFrame,
    config: UnifiedCampaignConfig,
) -> PreparedGame:
    geometry = geometry_for(game)
    development_slice, holdout_slice = split_development_holdout(len(frame), config.holdout_size)
    development = _normalise_development(frame.iloc[development_slice], geometry)
    holdout_rows = int(holdout_slice.stop - holdout_slice.start)
    folds = tuple(
        rolling_folds(
            len(development),
            folds=config.folds,
            test_size=config.test_size,
            min_train_size=config.min_train_size,
            gap=config.gap,
            expanding=True,
        )
    )
    if not folds:
        raise ValueError(f"{game}: no chronological folds can be constructed")

    data_payload = development[["draw_no", *geometry.column_names()]].to_dict(orient="records")
    data_hash = canonical_sha256(
        {
            "evidence_role": "CLEAN_DEVELOPMENT_OOF",
            "development_evidence_source_ids": list(config.development_evidence_source_ids),
            "data": data_payload,
        }
    )
    split_payload = _split_payload(folds, holdout_rows=holdout_rows)
    split_hash = canonical_sha256(split_payload)
    feature_payload = {
        "adapter": ADAPTER_IDENTITY,
        "feature_identity_schema": "accuracy-v2-feature-identities-v1",
        "feature_identities_sha256": canonical_sha256(feature_identities_payload()),
        "feature_manifest_sha256": feature_manifest_sha256(),
        "feature_selection_scope": config.feature_selection_scope,
        "outer_oof_feature_selection": "FORBIDDEN",
        "time_axis": "DRAW_STEP_7D",
        "train_fit_only": True,
        "target_mode": config.target_mode,
        "tau": config.tau,
        "paired_draw_bootstrap": {
            "unit": "DRAW",
            "repetitions": BOOTSTRAP_REPETITIONS,
            "seed": BOOTSTRAP_SEED,
            "confidence_level": BOOTSTRAP_CONFIDENCE_LEVEL,
        },
    }
    resource = ResourceBudget(
        cpu_count=config.cpu_count,
        gpu_count=config.gpu_count,
        gpu_memory_bytes=config.gpu_memory_bytes,
        wall_time_seconds=config.wall_time_seconds,
        max_trials=config.max_trials,
        parallel_trials=config.parallel_trials,
    )
    protocol = EvaluationProtocolV2(
        game_geometry=GameGeometryIdentity(
            game=geometry.key,
            family=geometry.family,
            positions=geometry.positions,
            universe_size=geometry.universe_size,
            value_min=geometry.value_min,
            value_max=geometry.value_max,
            ascending=geometry.ascending,
        ),
        data_snapshot=IdentityRef(identity=f"{game}-development-only", sha256=data_hash),
        split_manifest=IdentityRef(identity=f"{game}-rolling-folds", sha256=split_hash),
        feature_manifest=IdentityRef(
            identity=ADAPTER_IDENTITY,
            sha256=canonical_sha256(feature_payload),
        ),
        metric_manifest=MetricManifest(),
        baseline_manifest=BaselineManifest(),
        alpha=0.05,
        multiplicity_correction="holm",
        bootstrap_method="paired_draw_clustered_hit_at_1_ci95_seed20260814",
        bootstrap_repetitions=BOOTSTRAP_REPETITIONS,
        conformal_method="none-development-campaign",
        conformal_alpha=0.1,
        sentinel_inventory=(
            "chronology",
            "duplicate_draw_no",
            "domain",
            "prediction_before_actual",
        ),
        sentinel_repetitions=1,
        post_processing_identity=IdentityRef(
            identity=POST_PROCESSING_IDENTITY,
            sha256=_sha_text(POST_PROCESSING_IDENTITY),
        ),
        reconciliation_identity=IdentityRef(identity="none", sha256=_sha_text("none")),
        seed_inventory=config.seeds,
        search_space_identity=IdentityRef(
            identity="bounded-common-budget",
            sha256=canonical_sha256(
                {
                    "max_trials": config.max_trials,
                    "parallel_trials": config.parallel_trials,
                    "max_steps": config.max_steps,
                }
            ),
        ),
        resource_budget=resource,
        package_versions={
            "python": platform.python_version(),
            "numpy": np.__version__,
            "pandas": pd.__version__,
        },
        code_hash=_resolved_code_hash(config),
        git_commit=config.git_commit,
    )
    return PreparedGame(geometry, development, holdout_rows, folds, protocol)


def _legalise(values: np.ndarray, geometry: GameGeometry) -> np.ndarray:
    row = np.clip(np.rint(np.asarray(values, dtype=float)), geometry.value_min, geometry.value_max)
    if not geometry.ascending:
        return row.astype(int)
    row = np.sort(row)
    for index in range(1, len(row)):
        if row[index] <= row[index - 1]:
            row[index] = row[index - 1] + 1
    overflow = int(max(row[-1] - geometry.value_max, 0))
    if overflow:
        row -= overflow
        for index in range(1, len(row)):
            if row[index] <= row[index - 1]:
                row[index] = row[index - 1] + 1
    row = np.clip(row, geometry.value_min, geometry.value_max)
    geometry.validate_outcome(tuple(int(value) for value in row))
    return row.astype(int)


def _mode(values: np.ndarray) -> float:
    unique, counts = np.unique(values, return_counts=True)
    return float(unique[np.argmax(counts)])


def _baseline_prediction(
    baseline_id: str,
    history: pd.DataFrame,
    geometry: GameGeometry,
    *,
    seed: int,
    target_index: int,
) -> np.ndarray:
    columns = geometry.column_names()
    values = history[columns].to_numpy(dtype=float)
    if not len(values):
        raise ValueError("baseline requires non-empty training history")
    if baseline_id == "random":
        rng = np.random.default_rng(seed * 1_000_003 + target_index)
        universe = np.arange(geometry.value_min, geometry.value_max + 1)
        if geometry.family == "select":
            pred = np.sort(rng.choice(universe, size=geometry.positions, replace=False))
        else:
            pred = rng.choice(universe, size=geometry.positions, replace=True)
    elif baseline_id == "fixed":
        pred = np.asarray(theoretical_bounds(geometry, tau=1).tau_prediction, dtype=float)
    elif baseline_id == "mean":
        pred = values.mean(axis=0)
    elif baseline_id == "median":
        pred = np.median(values, axis=0)
    elif baseline_id == "last":
        pred = values[-1]
    elif baseline_id == "frequency":
        pred = np.asarray([_mode(values[:, slot]) for slot in range(geometry.positions)])
    elif baseline_id == "statistical_ar1":
        result: list[float] = []
        for slot in range(geometry.positions):
            series = values[:, slot]
            if len(series) < 3 or float(np.var(series[:-1])) == 0.0:
                result.append(float(series[-1]))
                continue
            x = np.column_stack([np.ones(len(series) - 1), series[:-1]])
            coef, *_ = np.linalg.lstsq(x, series[1:], rcond=None)
            result.append(float(coef[0] + coef[1] * series[-1]))
        pred = np.asarray(result)
    else:  # registry and implementation must stay aligned
        raise KeyError(f"unknown baseline {baseline_id!r}")
    return _legalise(np.asarray(pred, dtype=float), geometry)


def _slot_candidate_rows(
    history: pd.DataFrame,
    geometry: GameGeometry,
    *,
    target_mode: str,
    tau: int,
    query_only: bool,
) -> pd.DataFrame:
    """Game-agnostic slot-conditioned candidate matrix with Train-only history.

    Every feature for target row ``idx`` is computed from ``matrix[:idx]`` only (via
    :func:`compute_slot_features`), so no feature can observe row ``idx`` or any later row.
    """

    columns = geometry.column_names()
    matrix = history[columns].to_numpy(dtype=int)
    candidate_values = np.arange(geometry.value_min, geometry.value_max + 1, dtype=int)
    target_indexes = [len(matrix)] if query_only else list(range(len(matrix)))
    rows: list[dict[str, Any]] = []
    for idx in target_indexes:
        past = matrix[:idx]
        for slot in range(geometry.positions):
            for candidate in candidate_values:
                if query_only:
                    selected = 0
                elif target_mode == "exact_match":
                    selected = int(matrix[idx, slot] == candidate)
                elif target_mode == "within_tau":
                    selected = int(abs(int(matrix[idx, slot]) - int(candidate)) <= tau)
                else:  # pragma: no cover - guarded by pydantic Literal at config boundary
                    raise ValueError(f"unknown target_mode: {target_mode}")
                row: dict[str, Any] = {
                    "draw_no": idx + 1,
                    "candidate_number": int(candidate),
                    "slot_index": slot + 1,
                    "slot_scaled": float((slot + 1) / geometry.positions),
                    "candidate_scaled": float(
                        (candidate - geometry.value_min) / max(geometry.universe_size - 1, 1)
                    ),
                    "selected": selected,
                }
                row.update(compute_slot_features(past, slot, int(candidate), geometry))
                rows.append(row)
    return pd.DataFrame(rows)


def _entry_to_spec(entry: ModelEntry) -> ModelSpec:
    try:
        return get_model_spec(entry.model_id)
    except KeyError:
        return ModelSpec(
            model_id=entry.model_id,
            family=entry.family,
            library=entry.library,
            task="position_series" if entry.task == "position" else entry.task,
            class_name=entry.class_name,
            priority=entry.priority,
            package=entry.package,
            capabilities=entry.capabilities,
            default_params=dict(entry.default_params),
            notes=entry.notes,
        )


def _candidate_model_supported(spec: ModelSpec) -> bool:
    return spec.library in {"sklearn", "lightgbm", "xgboost", "catboost"}


def _decode_candidate_probability_matrix(
    matrix: np.ndarray,
    geometry: GameGeometry,
    *,
    tau: int,
    target_mode: str,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Decode the slot-conditioned binary candidate surface without inventing worker PMFs.

    ``target_mode="exact_match"`` means the model was trained against an exact-digit label, so
    ``matrix`` is a true positional PMF and the existing within-tau convolution decoder is the
    correct way to turn it into a Hit@±tau-optimal prediction.

    ``target_mode="within_tau"`` means the model was trained directly against the within-tau
    label, so ``matrix`` already *is* ``q(c) = P(|Y-c|<=tau)`` per candidate. Routing that
    surface through the within-tau convolution decoder would convolve the window a second time
    (double application), so it is decoded with the direct-utility objective instead: the raw
    scores are used as-is (argmax for digits, additive DP score for select games).
    """
    if target_mode == "exact_match":
        adapter_id = "row-normalized-slot-binary-probability-v1"
        objective = DecodeObjective.WITHIN_TAU
        distribution_semantics = "exact_digit_pmf"
        select_decoder_id = "within-tau-constrained-dp-v1"
        digit_decoder_id = "within-tau-independent-slot-v1"
    elif target_mode == "within_tau":
        adapter_id = "direct-utility-slot-binary-candidate-probability-v1"
        objective = DecodeObjective.DIRECT_UTILITY
        distribution_semantics = "direct_within_tau_utility_probability"
        select_decoder_id = "direct-utility-constrained-dp-v1"
        digit_decoder_id = "direct-utility-independent-slot-v1"
    else:  # pragma: no cover - guarded by pydantic Literal at config boundary
        raise ValueError(f"unknown target_mode: {target_mode}")

    if geometry.family == "select":
        values = decode_select_distribution(
            matrix,
            geometry,
            objective=objective,
            tau=tau,
        )
        decoder_id = select_decoder_id
    else:
        values = decode_digit_distribution(
            matrix,
            geometry,
            objective=objective,
            tau=tau,
        )
        decoder_id = digit_decoder_id
    return np.asarray(values, dtype=int), {
        "distribution_source": "slot_binary_candidate_probabilities",
        "distribution_adapter_id": adapter_id,
        "decoder_id": decoder_id,
        "decoder_objective": objective.value,
        "tau": tau,
        "target_mode": target_mode,
        "distribution_semantics": distribution_semantics,
    }


def _model_prediction(
    entry: ModelEntry,
    history: pd.DataFrame,
    geometry: GameGeometry,
    config: UnifiedCampaignConfig,
    *,
    seed: int,
) -> tuple[np.ndarray, dict[str, Any], np.ndarray | None]:
    if entry.task == "reconciliation":
        raise _NotRoutable("reconciliation methods are not standalone forecasters")
    if entry.model_id in {"uniform", "frequency", "position-median", "position-modal"}:
        raise _NotRoutable("catalog control is represented by the mandatory baseline suite")

    spec = _entry_to_spec(entry)
    if not spec.available:
        raise ModuleNotFoundError(f"optional package unavailable: {spec.package}")

    if entry.task == "candidate":
        if not _candidate_model_supported(spec):
            raise _NotRoutable(
                "candidate estimator has no unified point-forecast bridge: "
                f"{spec.library}/{spec.class_name}"
            )
        train = _slot_candidate_rows(
            history,
            geometry,
            target_mode=config.target_mode,
            tau=config.tau,
            query_only=False,
        )
        query = _slot_candidate_rows(
            history,
            geometry,
            target_mode=config.target_mode,
            tau=config.tau,
            query_only=True,
        )
        runtime = RuntimeModel(spec, seed=seed).fit_candidate(train)
        result = runtime.predict_candidate(query)
        probabilities = np.asarray(result.candidate_probabilities, dtype=float)
        expected = geometry.positions * geometry.universe_size
        if probabilities.shape != (expected,) or not np.isfinite(probabilities).all():
            raise ValueError(
                f"candidate probabilities must have shape ({expected},), got {probabilities.shape}"
            )
        matrix = probabilities.reshape(geometry.positions, geometry.universe_size)
        pred, decoder_metadata = _decode_candidate_probability_matrix(
            matrix,
            geometry,
            tau=config.tau,
            target_mode=config.target_mode,
        )
        direct_utility_surface = matrix if config.target_mode == "within_tau" else None
        return (
            pred,
            {
                "route": "slot_conditioned_candidate",
                "library": spec.library,
                "class_name": spec.class_name,
                "direct_utility_surface_sealed": direct_utility_surface is not None,
                **decoder_metadata,
            },
            direct_utility_surface,
        )

    if entry.task not in {"position", "position_series", "foundation"}:
        raise _NotRoutable(f"unsupported task for unified campaign: {entry.task}")

    worker_libraries = {
        "sklearn",
        "lightgbm",
        "statsforecast",
        "mlforecast",
        "neuralforecast",
        "neuralforecast_auto",
        "autogluon",
        "darts",
        "gluonts",
        "reservoirpy",
        "chronos",
        "timesfm",
        "transformers",
        "tirex",
        "uni2ts",
    }
    if spec.library not in worker_libraries:
        raise _NotRoutable(f"no PositionSeriesWorker route for library={spec.library}")
    if spec.class_name == "AutoHINT" and geometry.positions != 7:
        raise _UnsupportedGame("AutoHINT currently requires exactly seven coherent series")

    params = dict(spec.default_params)
    if spec.library == "neuralforecast":
        params.setdefault("max_steps", config.max_steps)
        if spec.class_name in {"TSMixer", "TimeMixer", "iTransformer"}:
            params["n_series"] = geometry.positions
    elif spec.library == "neuralforecast_auto":
        params.setdefault("num_samples", config.max_trials)
        params.setdefault("parallel_trials", config.parallel_trials)
        params.setdefault("cpus", 1)
        params.setdefault("gpus", 1 if config.device == "cuda" else 0)

    output = PositionSeriesWorker(
        spec,
        params,
        seed=seed,
        device=config.device,
        precision=config.precision,
        position_columns=geometry.column_names(),
    ).forecast(history)
    values = np.asarray(output.position_values, dtype=float)
    if values.shape != (geometry.positions,) or not np.isfinite(values).all():
        raise ValueError(
            f"worker output must have shape ({geometry.positions},), got {values.shape}"
        )
    return (
        _legalise(values, geometry),
        {
            "route": "position_series_worker",
            "library": spec.library,
            "class_name": spec.class_name,
            "distribution_source": "none",
            "distribution_adapter_id": "none",
            "decoder_id": "point-legalise-v1",
            "decoder_objective": "point",
            "worker": output.metadata,
        },
        None,
    )


def _canonical_metrics(
    actual: np.ndarray,
    predicted: np.ndarray,
    geometry: GameGeometry,
    *,
    tau: int,
) -> dict[str, Any]:
    raw = positional_metrics(actual, predicted, geometry, tau=tau)
    by_position = {
        str(position): float(raw[f"position_{position}_within_{tau}"])
        for position in range(1, geometry.positions + 1)
    }
    metrics: dict[str, Any] = {
        "hit_at_1": float(raw[f"element_within_{tau}"]),
        "position_hit_at_1": float(np.mean(list(by_position.values()))),
        "position_hit_at_1_by_position": by_position,
        "all_positions_hit_at_1": float(raw[f"row_within_{tau}"]),
        "mae": float(raw["position_mae"]),
        "mse": float(raw["position_mse"]),
        "rmse": float(raw["position_rmse"]),
    }
    metrics.update(
        {
            f"position_{position}_hit_at_1": float(by_position[str(position)])
            for position in range(1, geometry.positions + 1)
        }
    )
    return metrics


def _fold_metrics(
    records: list[dict[str, Any]],
    actual: np.ndarray,
    predicted: np.ndarray,
    geometry: GameGeometry,
    *,
    tau: int,
) -> dict[str, dict[str, Any]]:
    """Per-fold canonical metrics, keyed by ``fold_id``."""
    fold_ids = sorted({str(item["fold_id"]) for item in records})
    output: dict[str, dict[str, Any]] = {}
    for fold_id in fold_ids:
        indexes = [i for i, item in enumerate(records) if str(item["fold_id"]) == fold_id]
        output[fold_id] = _canonical_metrics(actual[indexes], predicted[indexes], geometry, tau=tau)
    return output


def _worst_fold_summary(fold_metrics: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Worst fold per required metric, tie-broken deterministically by ascending ``fold_id``."""
    output: dict[str, Any] = {}
    for metric_id in REQUIRED_POINT_METRICS:
        definition = metric_definition(metric_id)
        ordered = sorted(
            ((fold_id, float(metrics[metric_id])) for fold_id, metrics in fold_metrics.items()),
            key=lambda item: item[0],
        )
        if definition.direction is MetricDirection.MAXIMIZE:
            worst_fold, worst_value = min(ordered, key=lambda item: item[1])
        else:
            worst_fold, worst_value = max(ordered, key=lambda item: item[1])
        output[metric_id] = {"fold_id": worst_fold, "worst_value": worst_value}
    return output


def _write_prediction_lock(
    path: Path,
    *,
    protocol_hash: str,
    game: str,
    candidate_id: str,
    seed: int,
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    sealed_at = datetime.now(UTC).isoformat()
    payload = {
        "schema_version": "prediction-lock-v1",
        "protocol_hash": protocol_hash,
        "game": game,
        "candidate_id": candidate_id,
        "seed": seed,
        "actuals_known": False,
        "sealed_at_utc": sealed_at,
        "predictions": records,
    }
    data = canonical_json_bytes(payload) + b"\n"
    digest = hashlib.sha256(data).hexdigest()
    if path.exists():
        raise FileExistsError(f"refusing to overwrite prediction lock: {path}")
    with path.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return {"path": str(path), "sha256": digest, "sealed_at_utc": sealed_at, "bytes": len(data)}


def _direct_utility_diagnostics_from_records(
    records: list[dict[str, Any]],
    actual: np.ndarray,
    geometry: GameGeometry,
    *,
    tau: int,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Score sealed direct-utility surfaces only after target actuals are read."""

    indexes = [index for index, item in enumerate(records) if "direct_utility_surface" in item]
    if not indexes:
        return not_applicable_utility_diagnostics(), {}
    if len(indexes) != len(records):
        raise ValueError("direct-utility surfaces must be retained for every scored draw")
    if any(
        records[index].get("direct_utility_not_a_pmf") is not True
        or records[index].get("direct_utility_definition") != f"P(|Y-c|<={tau})"
        for index in indexes
    ):
        raise ValueError("sealed direct-utility metadata is incomplete")
    surfaces = np.asarray(
        [records[index]["direct_utility_surface"] for index in indexes], dtype=float
    )
    overall = direct_utility_diagnostics(
        actual[indexes],
        surfaces,
        value_min=geometry.value_min,
        value_max=geometry.value_max,
        tau=tau,
    )
    by_fold: dict[str, dict[str, Any]] = {}
    for fold_id in sorted({str(records[index]["fold_id"]) for index in indexes}):
        fold_indexes = [index for index in indexes if str(records[index]["fold_id"]) == fold_id]
        by_fold[fold_id] = direct_utility_diagnostics(
            actual[fold_indexes],
            np.asarray(
                [records[index]["direct_utility_surface"] for index in fold_indexes],
                dtype=float,
            ),
            value_min=geometry.value_min,
            value_max=geometry.value_max,
            tau=tau,
        )
    return overall, by_fold


def _evaluate_seed(
    prepared: PreparedGame,
    candidate_id: str,
    seed: int,
    config: UnifiedCampaignConfig,
    *,
    baseline_id: str | None = None,
    entry: ModelEntry | None = None,
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    runtime_samples: list[dict[str, Any]] = []
    for fold in prepared.folds:
        for draw_index in range(fold.test_start, fold.test_end):
            history = prepared.development.iloc[:draw_index].copy()
            started = time.perf_counter()
            direct_utility_surface: np.ndarray | None = None
            if baseline_id is not None:
                pred = _baseline_prediction(
                    baseline_id,
                    history,
                    prepared.geometry,
                    seed=seed,
                    target_index=draw_index,
                )
                metadata: dict[str, Any] = {
                    "route": "mandatory_baseline",
                    "baseline": baseline_id,
                    "distribution_source": "baseline_native",
                    "distribution_adapter_id": "none",
                    "decoder_id": f"baseline-{baseline_id}-v1",
                    "decoder_objective": "baseline_native",
                }
            else:
                if entry is None:
                    raise AssertionError("model entry is required")
                pred, metadata, direct_utility_surface = _model_prediction(
                    entry,
                    history,
                    prepared.geometry,
                    config,
                    seed=seed,
                )
            record: dict[str, Any] = {
                "fold_id": fold.fold_id,
                "draw_index": draw_index,
                "draw_no": int(prepared.development.iloc[draw_index]["draw_no"]),
                "prediction": [int(value) for value in pred],
            }
            if direct_utility_surface is not None:
                record["direct_utility_surface"] = direct_utility_surface.tolist()
                record["direct_utility_definition"] = f"P(|Y-c|<={config.tau})"
                record["direct_utility_not_a_pmf"] = True
            records.append(record)
            runtime_samples.append(
                {
                    "fold_id": fold.fold_id,
                    "draw_index": draw_index,
                    "elapsed_seconds": time.perf_counter() - started,
                    "metadata": metadata,
                }
            )

    safe_id = candidate_id.replace("/", "_")
    lock = _write_prediction_lock(
        config.output_dir
        / "prediction_locks"
        / prepared.geometry.key
        / safe_id
        / f"seed-{seed}.json",
        protocol_hash=prepared.protocol.protocol_hash,
        game=prepared.geometry.key,
        candidate_id=candidate_id,
        seed=seed,
        records=records,
    )

    # Target actuals are read only after the durable prediction lock exists.
    actual = np.asarray(
        [
            prepared.development.iloc[item["draw_index"]][
                prepared.geometry.column_names()
            ].to_numpy(dtype=float)
            for item in records
        ]
    )
    predicted = np.asarray([item["prediction"] for item in records], dtype=float)
    fold_metrics = _fold_metrics(records, actual, predicted, prepared.geometry, tau=config.tau)
    utility_diagnostics, fold_utility_diagnostics = _direct_utility_diagnostics_from_records(
        records,
        actual,
        prepared.geometry,
        tau=config.tau,
    )
    return {
        "seed": seed,
        "metrics": _canonical_metrics(actual, predicted, prepared.geometry, tau=config.tau),
        "fold_metrics": {str(fold_id): metrics for fold_id, metrics in fold_metrics.items()},
        "worst_fold": _worst_fold_summary(fold_metrics),
        "prediction_lock": lock,
        "runtime_samples": runtime_samples,
        "utility_calibration_diagnostics": utility_diagnostics,
        "fold_utility_calibration_diagnostics": fold_utility_diagnostics,
    }


def _seed_summaries(seed_results: list[dict[str, Any]], seeds: tuple[int, ...]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for metric_id in REQUIRED_POINT_METRICS:
        values = [
            SeedMetricValue(seed=int(item["seed"]), value=float(item["metrics"][metric_id]))
            for item in seed_results
        ]
        output[metric_id] = summarize_seed_metric(
            metric_id,
            values,
            expected_seeds=seeds,
        ).to_dict()
    return output


def _position_metric_ids(seed_results: list[dict[str, Any]]) -> list[str]:
    if not seed_results:
        return []
    keys = [
        key
        for key in seed_results[0]["metrics"]
        if key.startswith("position_") and key.endswith("_hit_at_1") and key != "position_hit_at_1"
    ]
    return sorted(keys, key=lambda item: int(item.split("_")[1]))


def _position_diagnostics(
    seed_results: list[dict[str, Any]],
    seeds: tuple[int, ...],
) -> dict[str, Any]:
    """Persist position × seed and position × fold evidence without assuming differences."""

    metric_ids = _position_metric_ids(seed_results)
    if not metric_ids:
        return {
            "position_metrics": [],
            "by_seed": [],
            "by_seed_and_fold": [],
            "seed_summary": {},
            "fold_summary": {},
            "heterogeneity_policy": position_heterogeneity_policy(),
        }
    expected_seed_set = set(seeds)
    observed_seed_set = {int(item["seed"]) for item in seed_results}
    if observed_seed_set != expected_seed_set:
        raise ValueError("position diagnostics require every approved seed")

    by_seed = [
        {
            "seed": int(item["seed"]),
            **{metric_id: float(item["metrics"][metric_id]) for metric_id in metric_ids},
        }
        for item in sorted(seed_results, key=lambda item: int(item["seed"]))
    ]
    by_seed_and_fold: list[dict[str, Any]] = []
    for item in sorted(seed_results, key=lambda item: int(item["seed"])):
        for fold_id, metrics in sorted(item["fold_metrics"].items()):
            by_seed_and_fold.append(
                {
                    "seed": int(item["seed"]),
                    "fold_id": str(fold_id),
                    **{metric_id: float(metrics[metric_id]) for metric_id in metric_ids},
                }
            )

    seed_summary = {
        metric_id: summarize_position_values([float(row[metric_id]) for row in by_seed])
        for metric_id in metric_ids
    }
    fold_summary: dict[str, dict[str, dict[str, float | int]]] = {}
    for fold_id in sorted({str(row["fold_id"]) for row in by_seed_and_fold}):
        rows = [row for row in by_seed_and_fold if str(row["fold_id"]) == fold_id]
        if {int(row["seed"]) for row in rows} != expected_seed_set:
            raise ValueError(f"position diagnostics missing an approved seed for {fold_id}")
        fold_summary[fold_id] = {
            metric_id: summarize_position_values([float(row[metric_id]) for row in rows])
            for metric_id in metric_ids
        }

    return {
        "position_metrics": metric_ids,
        "by_seed": by_seed,
        "by_seed_and_fold": by_seed_and_fold,
        "seed_summary": seed_summary,
        "fold_summary": fold_summary,
        "heterogeneity_policy": position_heterogeneity_policy(),
    }


def _utility_diagnostics_summary(seed_results: list[dict[str, Any]]) -> dict[str, Any]:
    applicable = [
        item["utility_calibration_diagnostics"]
        for item in seed_results
        if item["utility_calibration_diagnostics"].get("applicable") is True
    ]
    if not applicable:
        return not_applicable_utility_diagnostics()
    metrics = (
        "binary_utility_brier_score",
        "utility_ece",
        "binary_utility_log_loss",
    )
    return {
        "applicable": True,
        "diagnostic_only": True,
        "primary_promotion_metric": False,
        "probabilities_must_sum_to_one": False,
        "seed_count": len(applicable),
        **{
            metric_id: summarize_position_values([float(item[metric_id]) for item in applicable])
            for metric_id in metrics
        },
    }


def _worst_fold_hit_at_1(seed_results: list[dict[str, Any]]) -> float:
    values = [
        float(metrics["hit_at_1"])
        for seed_result in seed_results
        for metrics in seed_result["fold_metrics"].values()
    ]
    if not values:
        raise ValueError("worst-fold summary requires at least one fold metric")
    return float(min(values))


def _result_from_failure(
    *,
    game: str,
    candidate_id: str,
    source: str,
    status: Status,
    reason: str,
    library: str,
    task: str,
    protocol_hash: str,
) -> dict[str, Any]:
    return {
        "game": game,
        "candidate_id": candidate_id,
        "source": source,
        "library": library,
        "task": task,
        "status": status,
        "reason": reason,
        "protocol_hash": protocol_hash,
        "seed_results": [],
        "seed_summary": {},
    }


def _evaluate_candidate(
    prepared: PreparedGame,
    config: UnifiedCampaignConfig,
    *,
    candidate_id: str,
    source: str,
    library: str,
    task: str,
    baseline_id: str | None = None,
    entry: ModelEntry | None = None,
) -> dict[str, Any]:
    seed_results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for seed in config.seeds:
        try:
            seed_results.append(
                _evaluate_seed(
                    prepared,
                    candidate_id,
                    seed,
                    config,
                    baseline_id=baseline_id,
                    entry=entry,
                )
            )
        except _UnsupportedGame as exc:
            return _result_from_failure(
                game=prepared.geometry.key,
                candidate_id=candidate_id,
                source=source,
                status="UNSUPPORTED_GAME",
                reason=str(exc),
                library=library,
                task=task,
                protocol_hash=prepared.protocol.protocol_hash,
            )
        except _NotRoutable as exc:
            status: Status = "NON_STANDALONE_METHOD" if task == "reconciliation" else "NOT_ROUTABLE"
            return _result_from_failure(
                game=prepared.geometry.key,
                candidate_id=candidate_id,
                source=source,
                status=status,
                reason=str(exc),
                library=library,
                task=task,
                protocol_hash=prepared.protocol.protocol_hash,
            )
        except ModuleNotFoundError as exc:
            return _result_from_failure(
                game=prepared.geometry.key,
                candidate_id=candidate_id,
                source=source,
                status="UNAVAILABLE",
                reason=str(exc),
                library=library,
                task=task,
                protocol_hash=prepared.protocol.protocol_hash,
            )
        except Exception as exc:  # noqa: BLE001 - fail-visible campaign rows
            failures.append({"seed": seed, "type": type(exc).__name__, "reason": str(exc)})
    if len(seed_results) != len(config.seeds):
        return {
            "game": prepared.geometry.key,
            "candidate_id": candidate_id,
            "source": source,
            "library": library,
            "task": task,
            "status": "PARTIAL_SEEDS" if seed_results else "FAILED",
            "reason": "one or more approved seeds failed",
            "failures": failures,
            "protocol_hash": prepared.protocol.protocol_hash,
            "seed_results": seed_results,
            "seed_summary": {},
        }
    return {
        "game": prepared.geometry.key,
        "candidate_id": candidate_id,
        "source": source,
        "library": library,
        "task": task,
        "status": "SUCCEEDED",
        "reason": "",
        "failures": failures,
        "protocol_hash": prepared.protocol.protocol_hash,
        "seed_results": seed_results,
        "seed_summary": _seed_summaries(seed_results, config.seeds),
        "position_diagnostics": _position_diagnostics(seed_results, config.seeds),
        "utility_calibration_diagnostics": _utility_diagnostics_summary(seed_results),
    }


def _selected_entries(config: UnifiedCampaignConfig) -> list[ModelEntry]:
    entries = build_catalog()
    if config.model_ids is None:
        return entries
    wanted = set(config.model_ids)
    by_id = {entry.model_id: entry for entry in entries}
    missing = sorted(wanted.difference(by_id))
    if missing:
        raise KeyError(f"unknown model IDs: {missing}")
    return [entry for entry in entries if entry.model_id in wanted]


def build_campaign_plan(config: UnifiedCampaignConfig) -> list[dict[str, str]]:
    """Return the complete requested catalog x game matrix without executing models."""

    entries = _selected_entries(config)
    return [
        {
            "game": game,
            "candidate_id": entry.model_id,
            "library": entry.library,
            "task": entry.task,
        }
        for game in config.games
        for entry in entries
    ]


def _leaderboards(
    results: list[dict[str, Any]], games: tuple[str, ...]
) -> dict[str, list[dict[str, Any]]]:
    boards: dict[str, list[dict[str, Any]]] = {}
    for game in games:
        rows = [row for row in results if row["game"] == game and row["status"] == "SUCCEEDED"]
        rows.sort(
            key=lambda row: (
                -float(row["seed_summary"]["hit_at_1"]["mean"]),
                -float(row["seed_summary"]["all_positions_hit_at_1"]["mean"]),
                float(row["seed_summary"]["mae"]["mean"]),
                row["candidate_id"],
            )
        )
        boards[game] = [
            {
                "rank": index + 1,
                "candidate_id": row["candidate_id"],
                "source": row["source"],
                "library": row["library"],
                "hit_at_1": row["seed_summary"]["hit_at_1"]["mean"],
                "all_positions_hit_at_1": row["seed_summary"]["all_positions_hit_at_1"]["mean"],
                "mae": row["seed_summary"]["mae"]["mean"],
                "rmse": row["seed_summary"]["rmse"]["mean"],
            }
            for index, row in enumerate(rows)
        ]
    return boards


def _macro_summary(results: list[dict[str, Any]], games: tuple[str, ...]) -> list[dict[str, Any]]:
    by_candidate: dict[str, list[dict[str, Any]]] = {}
    for row in results:
        if row["source"] != "catalog":
            continue
        by_candidate.setdefault(row["candidate_id"], []).append(row)
    summary: list[dict[str, Any]] = []
    for candidate_id, rows in by_candidate.items():
        succeeded = [row for row in rows if row["status"] == "SUCCEEDED"]
        complete = len(succeeded) == len(games)
        summary.append(
            {
                "candidate_id": candidate_id,
                "games_requested": len(games),
                "games_succeeded": len(succeeded),
                "all_games_complete": complete,
                "macro_hit_at_1": float(
                    np.mean([row["seed_summary"]["hit_at_1"]["mean"] for row in succeeded])
                )
                if complete
                else None,
                "macro_mae": float(
                    np.mean([row["seed_summary"]["mae"]["mean"] for row in succeeded])
                )
                if complete
                else None,
                "statuses": {row["game"]: row["status"] for row in rows},
            }
        )
    summary.sort(
        key=lambda row: (
            not row["all_games_complete"],
            -(row["macro_hit_at_1"] or -1.0),
            row["candidate_id"],
        )
    )
    return summary


def _locked_prediction_tensor(
    row: dict[str, Any],
    prepared: PreparedGame,
    seeds: tuple[int, ...],
) -> tuple[np.ndarray, np.ndarray, dict[str, list[dict[str, Any]]]]:
    """Load only sealed prediction records and align every seed by draw identity."""

    by_seed = {int(item["seed"]): item for item in row["seed_results"]}
    if set(by_seed) != set(seeds):
        raise ValueError("paired draw evidence requires every approved seed")
    expected_keys: list[tuple[str, int, int]] | None = None
    actual: np.ndarray | None = None
    predictions: list[np.ndarray] = []
    locks: dict[str, list[dict[str, Any]]] = {row["candidate_id"]: []}
    for seed in seeds:
        seed_result = by_seed[seed]
        lock = seed_result["prediction_lock"]
        payload = json.loads(Path(lock["path"]).read_text(encoding="utf-8"))
        if payload.get("actuals_known") is not False:
            raise ValueError("paired evidence prediction lock must predate actual reads")
        if payload.get("candidate_id") != row["candidate_id"] or int(payload.get("seed")) != seed:
            raise ValueError("prediction lock identity does not match candidate/seed")
        records = payload.get("predictions")
        if not isinstance(records, list) or not records:
            raise ValueError("prediction lock contains no records")
        keys = [
            (str(item["fold_id"]), int(item["draw_index"]), int(item["draw_no"]))
            for item in records
        ]
        if expected_keys is None:
            expected_keys = keys
            actual = np.asarray(
                [
                    prepared.development.iloc[draw_index][
                        prepared.geometry.column_names()
                    ].to_numpy(dtype=float)
                    for _, draw_index, _ in keys
                ],
                dtype=float,
            )
        elif keys != expected_keys:
            raise ValueError("paired arms must have identically aligned draw locks")
        prediction = np.asarray([item["prediction"] for item in records], dtype=float)
        if actual is None or prediction.shape != actual.shape:
            raise ValueError("prediction lock geometry does not match paired draw actuals")
        predictions.append(prediction)
        locks[row["candidate_id"]].append(
            {"seed": seed, "path": lock["path"], "sha256": lock["sha256"]}
        )
    if actual is None:
        raise AssertionError("approved seed inventory unexpectedly produced no locks")
    return actual, np.asarray(predictions, dtype=float), locks


def _paired_draw_and_development_decisions(
    prepared: Mapping[str, PreparedGame],
    results: list[dict[str, Any]],
    config: UnifiedCampaignConfig,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build retained A/B/C draw evidence and development-only decisions when requested."""

    bootstrap_policy = {
        "bootstrap_unit": "DRAW",
        "positions_kept_together": True,
        "seed_aggregation_within_draw": "mean_hit_at_1",
        "repetitions": BOOTSTRAP_REPETITIONS,
        "seed": BOOTSTRAP_SEED,
        "confidence_level": BOOTSTRAP_CONFIDENCE_LEVEL,
    }
    if config.comparison_arms is None:
        not_requested = {
            "schema_version": "accuracy-v2-paired-draw-statistics-v1",
            "status": "NOT_REQUESTED",
            "reason": "comparison_arms must explicitly name A, B, and C; no implicit selection",
            "bootstrap": bootstrap_policy,
        }
        return not_requested, {
            "schema_version": "accuracy-v2-development-promotion-v1",
            "status": "NOT_REQUESTED",
            "automatic_promotion": False,
            "reason": "no explicit A/B/C development comparison was requested",
        }

    arm_ids = {
        label: candidate_id
        for label, candidate_id in zip("ABC", config.comparison_arms, strict=True)
    }
    paired_by_game: dict[str, dict[str, Any]] = {}
    decisions_by_game: dict[str, dict[str, Any]] = {}
    for game, game_prepared in prepared.items():
        rows = [row for row in results if row["game"] == game]
        by_candidate = {str(row["candidate_id"]): row for row in rows}
        missing = [
            candidate_id for candidate_id in arm_ids.values() if candidate_id not in by_candidate
        ]
        failed = [
            candidate_id
            for candidate_id in arm_ids.values()
            if candidate_id in by_candidate and by_candidate[candidate_id]["status"] != "SUCCEEDED"
        ]
        if missing or failed:
            paired_by_game[game] = {
                "status": "UNAVAILABLE",
                "arms": arm_ids,
                "missing_candidate_ids": missing,
                "non_succeeded_candidate_ids": failed,
            }
            decisions_by_game[game] = {
                "status": "UNAVAILABLE",
                "automatic_promotion": False,
                "reason": "paired draw evidence is incomplete",
            }
            continue

        actual: np.ndarray | None = None
        arm_predictions: dict[str, np.ndarray] = {}
        locks: list[dict[str, Any]] = []
        for arm, candidate_id in arm_ids.items():
            arm_actual, prediction, arm_locks = _locked_prediction_tensor(
                by_candidate[candidate_id], game_prepared, config.seeds
            )
            if actual is None:
                actual = arm_actual
            elif not np.array_equal(actual, arm_actual):
                raise ValueError("paired arms do not share the same target draws")
            arm_predictions[arm] = prediction
            locks.extend(arm_locks[candidate_id])
        if actual is None:
            raise AssertionError("no paired actual matrix constructed")
        statistics = paired_abc_draw_statistics(actual, arm_predictions)
        paired_by_game[game] = {
            **statistics,
            "arms": arm_ids,
            "prediction_locks": locks,
        }

        decisions: dict[str, Any] = {}
        for comparison, statistic in statistics["comparisons"].items():
            reference_arm = str(statistic["left_arm"])
            candidate_arm = str(statistic["right_arm"])
            reference = by_candidate[arm_ids[reference_arm]]
            candidate = by_candidate[arm_ids[candidate_arm]]
            decisions[comparison] = assess_development_improvement(
                candidate_model_id=arm_ids[candidate_arm],
                reference_model_id=arm_ids[reference_arm],
                candidate_hit_at_1_mean=float(candidate["seed_summary"]["hit_at_1"]["mean"]),
                reference_hit_at_1_mean=float(reference["seed_summary"]["hit_at_1"]["mean"]),
                candidate_worst_seed_hit_at_1=float(
                    candidate["seed_summary"]["hit_at_1"]["worst_value"]
                ),
                reference_worst_seed_hit_at_1=float(
                    reference["seed_summary"]["hit_at_1"]["worst_value"]
                ),
                candidate_worst_fold_hit_at_1=_worst_fold_hit_at_1(candidate["seed_results"]),
                reference_worst_fold_hit_at_1=_worst_fold_hit_at_1(reference["seed_results"]),
                paired_draw_evidence_retained=statistics["status"] == "RETAINED",
            )
        decisions_by_game[game] = {
            "status": "RETAINED",
            "arms": arm_ids,
            "decisions": decisions,
            "automatic_promotion": False,
        }

    overall_status = (
        "RETAINED"
        if all(item.get("status") == "RETAINED" for item in paired_by_game.values())
        else "PARTIAL"
    )
    return {
        "schema_version": "accuracy-v2-paired-draw-statistics-v1",
        "status": overall_status,
        "bootstrap": bootstrap_policy,
        "games": paired_by_game,
    }, {
        "schema_version": "accuracy-v2-development-promotion-v1",
        "status": overall_status,
        "games": decisions_by_game,
        "automatic_promotion": False,
    }


def run_unified_campaign(
    frames: Mapping[str, pd.DataFrame],
    config: UnifiedCampaignConfig,
) -> dict[str, Any]:
    """Execute the complete requested model x game campaign and write immutable evidence."""

    assert_not_historical_evaluation_source(config.development_evidence_source_ids)
    if config.feature_selection_scope != "frozen_all_groups":
        raise NotImplementedError(
            "feature subset selection is not implemented; future selection must be entirely "
            "inside inner Train OOF"
        )
    output = config.output_dir
    if output.exists():
        raise FileExistsError(f"refusing to reuse campaign output directory: {output}")
    output.mkdir(parents=True)
    feature_identities = feature_identities_payload()
    (output / "FEATURE_IDENTITIES.json").write_bytes(
        canonical_json_bytes(feature_identities) + b"\n"
    )
    (output / "HISTORICAL_PRIOR_POLICY.json").write_bytes(
        canonical_json_bytes(historical_prior_policy()) + b"\n"
    )
    entries = _selected_entries(config)
    plan = build_campaign_plan(config)
    expected_pairs = len(entries) * len(config.games)
    if len(plan) != expected_pairs:
        raise AssertionError("campaign plan does not cover every requested model/game pair")

    prepared: dict[str, PreparedGame] = {}
    for game in config.games:
        if game not in frames:
            raise KeyError(f"missing input frame for game={game}")
        prepared[game] = _prepare_game(game, frames[game], config)
        write_protocol_artifact(output / "protocols" / f"{game}.json", prepared[game].protocol)

    results: list[dict[str, Any]] = []
    for game in config.games:
        context = prepared[game]
        for baseline_id in REQUIRED_BASELINE_IDS:
            results.append(
                _evaluate_candidate(
                    context,
                    config,
                    candidate_id=f"baseline:{baseline_id}",
                    source="baseline",
                    library="baseline",
                    task="position",
                    baseline_id=baseline_id,
                )
            )
        for entry in entries:
            results.append(
                _evaluate_candidate(
                    context,
                    config,
                    candidate_id=entry.model_id,
                    source="catalog",
                    library=entry.library,
                    task=entry.task,
                    entry=entry,
                )
            )

    catalog_results = [row for row in results if row["source"] == "catalog"]
    if len(catalog_results) != expected_pairs:
        raise AssertionError("result matrix lost one or more model/game combinations")
    pair_keys = {(row["game"], row["candidate_id"]) for row in catalog_results}
    if len(pair_keys) != expected_pairs:
        raise AssertionError("result matrix contains duplicate or missing model/game pairs")

    leaderboards = _leaderboards(results, config.games)
    macro = _macro_summary(results, config.games)
    paired_draw_statistics, development_promotion = _paired_draw_and_development_decisions(
        prepared,
        results,
        config,
    )
    position_diagnostics = {
        "schema_version": "accuracy-v2-position-diagnostics-v1",
        "status": "RETAINED",
        "games": {
            game: {
                row["candidate_id"]: row["position_diagnostics"]
                for row in results
                if row["game"] == game and row["status"] == "SUCCEEDED"
            }
            for game in config.games
        },
    }
    (output / "PAIRED_DRAW_STATISTICS.json").write_bytes(
        canonical_json_bytes(paired_draw_statistics) + b"\n"
    )
    (output / "DEVELOPMENT_PROMOTION.json").write_bytes(
        canonical_json_bytes(development_promotion) + b"\n"
    )
    (output / "POSITION_DIAGNOSTICS.json").write_bytes(
        canonical_json_bytes(position_diagnostics) + b"\n"
    )
    status_counts: dict[str, int] = {}
    for row in catalog_results:
        status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1
    summary = {
        "schema_version": CAMPAIGN_SCHEMA_VERSION,
        "status": "SUCCEEDED" if status_counts.get("SUCCEEDED", 0) == expected_pairs else "PARTIAL",
        "created_at_utc": datetime.now(UTC).isoformat(),
        "git_commit": config.git_commit,
        "code_hash": _resolved_code_hash(config),
        "games": list(config.games),
        "catalog_models": len(entries),
        "expected_model_game_pairs": expected_pairs,
        "observed_model_game_pairs": len(catalog_results),
        "matrix_complete": len(catalog_results) == expected_pairs
        and len(pair_keys) == expected_pairs,
        "status_counts": status_counts,
        "primary_metric": "hit_at_1",
        "required_metrics": list(REQUIRED_POINT_METRICS),
        "required_baselines": list(REQUIRED_BASELINE_IDS),
        "seeds": list(config.seeds),
        "feature_identities_sha256": canonical_sha256(feature_identities),
        "feature_selection_scope": config.feature_selection_scope,
        "outer_oof_feature_selection": "FORBIDDEN",
        "development_evidence_source_ids": list(config.development_evidence_source_ids),
        "hypothesis_prior_source_ids": list(config.hypothesis_prior_source_ids),
        "historical_prior_policy": historical_prior_policy(),
        "paired_draw_statistics": paired_draw_statistics,
        "development_promotion": development_promotion,
        "position_heterogeneity_policy": position_heterogeneity_policy(),
        "holdout_evaluated": False,
        "prospective_evaluated": False,
        "promotion": False,
        "results": results,
        "leaderboards": leaderboards,
        "macro_summary": macro,
    }
    (output / "campaign_summary.json").write_bytes(canonical_json_bytes(summary) + b"\n")

    flat_rows: list[dict[str, Any]] = []
    for row in results:
        flat = {
            "game": row["game"],
            "candidate_id": row["candidate_id"],
            "source": row["source"],
            "library": row["library"],
            "task": row["task"],
            "status": row["status"],
            "reason": row.get("reason", ""),
            "protocol_hash": row["protocol_hash"],
        }
        for metric_id in REQUIRED_POINT_METRICS:
            summary_item = row.get("seed_summary", {}).get(metric_id)
            flat[f"{metric_id}_mean"] = summary_item["mean"] if summary_item else None
            flat[f"{metric_id}_variance"] = (
                summary_item["population_variance"] if summary_item else None
            )
            flat[f"{metric_id}_worst"] = summary_item["worst_value"] if summary_item else None
            flat[f"{metric_id}_worst_seed"] = summary_item["worst_seed"] if summary_item else None
        position_summary = row.get("position_diagnostics", {}).get("seed_summary", {})
        for metric_id, summary_item in position_summary.items():
            flat[f"{metric_id}_mean"] = summary_item["mean"]
            flat[f"{metric_id}_worst"] = summary_item["minimum"]
        flat_rows.append(flat)
    pd.DataFrame(flat_rows).to_csv(output / "model_game_results.csv", index=False)
    pd.DataFrame(macro).to_csv(output / "all_game_macro_summary.csv", index=False)

    artifact_paths = sorted(
        path for path in output.rglob("*") if path.is_file() and path.name != "SHA256SUMS"
    )
    checksum_lines = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(output).as_posix()}"
        for path in artifact_paths
    ]
    (output / "SHA256SUMS").write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")
    return summary
