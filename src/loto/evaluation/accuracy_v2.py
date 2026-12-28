"""Frozen Numbers4 Accuracy-v2 development-evidence contracts.

This module deliberately separates development evidence from historical hypotheses,
utility calibration diagnostics from the primary metric, and a development-improvement
decision from any deployment or production-promotion action.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from statistics import fmean, pstdev, pvariance
from typing import Any

import numpy as np

from loto.evaluation.hit_pm1 import hit_pm1_matrix, to_integer_forecast
from loto.evaluation.metrics import brier_score, expected_calibration_error, log_loss

HISTORICAL_ARCHIVE_ID = "時系列予測モデル_精度解析結果_2025-08-21"
HISTORICAL_ARCHIVE_ROLE = "HYPOTHESIS_GENERATION_ONLY"
HISTORICAL_ARCHIVE_FORBIDDEN_USES: tuple[str, ...] = (
    "TRAINING",
    "VALIDATION",
    "OOF",
    "HOLDOUT",
    "PROSPECTIVE",
    "DIRECT_MODEL_SELECTION",
)

BOOTSTRAP_REPETITIONS = 10_000
BOOTSTRAP_SEED = 20_260_814
BOOTSTRAP_CONFIDENCE_LEVEL = 0.95
UTILITY_ECE_BINS = 10
STRONG_IMPROVEMENT_DELTA_HIT_AT_1 = 0.02
# No numerical tolerance was supplied for "materially".  Zero is deliberately
# conservative and freezes an auditable rule rather than silently inventing leeway.
WORST_CASE_MATERIAL_DETERIORATION_TOLERANCE = 0.0
STRETCH_HIT_AT_1_TARGET = 0.90


def historical_prior_policy() -> dict[str, Any]:
    """Return the immutable, non-evaluative policy for the named archive."""

    return {
        "schema_version": "accuracy-v2-historical-prior-v1",
        "archive_id": HISTORICAL_ARCHIVE_ID,
        "evidence_role": HISTORICAL_ARCHIVE_ROLE,
        "allowed_use": "HYPOTHESIS_GENERATION_ONLY",
        "forbidden_uses": list(HISTORICAL_ARCHIVE_FORBIDDEN_USES),
        "feature_expansion": "NOT_ASSUMED_BENEFICIAL",
        "model_search_priors_only": ["TiDE", "DLinear", "Informer"],
        "numbers4_validation_evidence": False,
        "leaderboard_values_usable_for_promotion": False,
    }


def assert_not_historical_evaluation_source(source_ids: Sequence[str]) -> None:
    """Fail closed if the frozen archive is supplied as development evidence.

    The caller provides source identities rather than paths so this guard also works for
    staged datasets and in-memory frames.  The archive remains usable only as separate
    hypothesis metadata and is never accepted by this development evaluator.
    """

    for source_id in source_ids:
        if HISTORICAL_ARCHIVE_ID in str(source_id):
            raise ValueError(
                f"{HISTORICAL_ARCHIVE_ID} is frozen hypothesis-generation evidence only; "
                "it cannot be used for training, validation, OOF, holdout, prospective, "
                "or direct model-selection evidence"
            )


def _as_draw_seed_position_tensor(
    actual: np.ndarray,
    prediction: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Validate a draw-clustered prediction tensor without flattening positions or seeds."""

    actual_values = np.asarray(actual, dtype=float)
    predicted_values = np.asarray(prediction, dtype=float)
    if actual_values.ndim != 2:
        raise ValueError("actual values must have shape (draws, positions)")
    if predicted_values.ndim == 2:
        predicted_values = predicted_values[None, :, :]
    if predicted_values.ndim != 3:
        raise ValueError(
            "predictions must have shape (draws, positions) or (seeds, draws, positions)"
        )
    if predicted_values.shape[1:] != actual_values.shape:
        raise ValueError(
            "prediction draw/position dimensions must match actual values: "
            f"expected (*, {actual_values.shape[0]}, {actual_values.shape[1]}), "
            f"got {predicted_values.shape}"
        )
    if actual_values.shape[0] == 0 or actual_values.shape[1] == 0:
        raise ValueError("at least one complete draw and one position are required")
    if not np.isfinite(actual_values).all() or not np.isfinite(predicted_values).all():
        raise ValueError("actual and prediction values must be finite")
    return actual_values, predicted_values


def draw_clustered_hit_at_1_scores(actual: np.ndarray, prediction: np.ndarray) -> np.ndarray:
    """Return one Hit@±1 score per draw, retaining all positions as a cluster.

    For multi-seed predictions, seed scores are averaged *within the same draw* before
    bootstrap sampling.  Consequently a draw remains the sole resampling unit; neither
    candidate rows nor individual seed-position predictions become observations.
    """

    actual_values, predicted_values = _as_draw_seed_position_tensor(actual, prediction)
    per_seed_draw = np.mean(
        hit_pm1_matrix(
            np.broadcast_to(actual_values, predicted_values.shape),
            to_integer_forecast(predicted_values),
        ),
        axis=2,
        dtype=float,
    )
    return np.mean(per_seed_draw, axis=0, dtype=float)


def paired_draw_hit_at_1_ci(
    actual: np.ndarray,
    left_prediction: np.ndarray,
    right_prediction: np.ndarray,
    *,
    repetitions: int = BOOTSTRAP_REPETITIONS,
    seed: int = BOOTSTRAP_SEED,
    confidence_level: float = BOOTSTRAP_CONFIDENCE_LEVEL,
) -> dict[str, Any]:
    """Paired draw-level bootstrap for ``right - left`` Hit@±1.

    The implementation intentionally creates one score per draw first and samples only
    draw indexes.  It never flattens positions, candidate values, or seeds.
    """

    if repetitions != BOOTSTRAP_REPETITIONS:
        raise ValueError(f"bootstrap repetitions are frozen at {BOOTSTRAP_REPETITIONS}")
    if seed != BOOTSTRAP_SEED:
        raise ValueError(f"bootstrap seed is frozen at {BOOTSTRAP_SEED}")
    if not math.isclose(confidence_level, BOOTSTRAP_CONFIDENCE_LEVEL, abs_tol=1e-12):
        raise ValueError(f"bootstrap confidence level is frozen at {BOOTSTRAP_CONFIDENCE_LEVEL}")

    actual_values, left_values = _as_draw_seed_position_tensor(actual, left_prediction)
    _, right_values = _as_draw_seed_position_tensor(actual_values, right_prediction)
    if left_values.shape != right_values.shape:
        raise ValueError("paired arms must have the same seed, draw, and position shape")
    left_scores = draw_clustered_hit_at_1_scores(actual_values, left_values)
    right_scores = draw_clustered_hit_at_1_scores(actual_values, right_values)
    difference = right_scores - left_scores
    draw_count = int(difference.size)
    rng = np.random.default_rng(seed)
    sampled_indexes = rng.integers(0, draw_count, size=(repetitions, draw_count))
    bootstrap_means = np.mean(difference[sampled_indexes], axis=1)
    alpha = (1.0 - confidence_level) / 2.0
    lower, upper = np.quantile(bootstrap_means, (alpha, 1.0 - alpha))
    return {
        "bootstrap_unit": "DRAW",
        "positions_kept_together": int(actual_values.shape[1]),
        "seed_count_per_arm": int(left_values.shape[0]),
        "seed_aggregation_within_draw": "mean_hit_at_1",
        "draw_count": draw_count,
        "repetitions": repetitions,
        "seed": seed,
        "confidence_level": confidence_level,
        "left_hit_at_1_mean": float(np.mean(left_scores)),
        "right_hit_at_1_mean": float(np.mean(right_scores)),
        "delta_hit_at_1": float(np.mean(difference)),
        "ci_lower": float(lower),
        "ci_upper": float(upper),
        "ci95": [float(lower), float(upper)],
        "probability_positive": float(np.mean(bootstrap_means > 0.0)),
    }


def paired_abc_draw_statistics(
    actual: np.ndarray,
    arm_predictions: Mapping[str, np.ndarray],
) -> dict[str, Any]:
    """Retain the pre-frozen B−A, C−A, and C−B draw-level comparisons."""

    required = ("A", "B", "C")
    missing = [name for name in required if name not in arm_predictions]
    if missing:
        raise ValueError(f"paired A/B/C evidence is missing arms: {missing}")
    pairs = (("B-A", "A", "B"), ("C-A", "A", "C"), ("C-B", "B", "C"))
    comparisons: dict[str, dict[str, Any]] = {}
    for label, left, right in pairs:
        comparisons[label] = {
            "left_arm": left,
            "right_arm": right,
            **paired_draw_hit_at_1_ci(
                actual,
                arm_predictions[left],
                arm_predictions[right],
            ),
        }
    return {
        "schema_version": "accuracy-v2-paired-draw-statistics-v1",
        "status": "RETAINED",
        "metric": "Hit@±1",
        "comparisons": comparisons,
    }


def direct_utility_diagnostics(
    actual: np.ndarray,
    utility_scores: np.ndarray,
    *,
    value_min: int,
    value_max: int,
    tau: int = 1,
    ece_bins: int = UTILITY_ECE_BINS,
) -> dict[str, Any]:
    """Score ``q(c)=P(|Y-c|<=tau)`` as independent binary utilities.

    A direct utility surface is explicitly *not* a categorical PMF.  Rows are neither
    checked nor normalised to sum to one.
    """

    actual_values = np.asarray(actual, dtype=float)
    scores = np.asarray(utility_scores, dtype=float)
    candidate_values = np.arange(value_min, value_max + 1, dtype=float)
    expected = (*actual_values.shape, len(candidate_values))
    if actual_values.ndim != 2:
        raise ValueError("actual values must have shape (draws, positions)")
    if scores.shape != expected:
        raise ValueError(f"utility scores must have shape {expected}, got {scores.shape}")
    if tau < 0:
        raise ValueError("tau must be >= 0")
    if not np.isfinite(actual_values).all():
        raise ValueError("actual values must be finite")
    if not np.isfinite(scores).all() or np.any(scores < 0.0) or np.any(scores > 1.0):
        raise ValueError("utility scores must be finite probabilities in [0, 1]")
    labels = (np.abs(actual_values[:, :, None] - candidate_values[None, None, :]) <= tau).astype(
        float
    )
    flattened_labels = labels.ravel()
    flattened_scores = scores.ravel()
    return {
        "applicable": True,
        "diagnostic_only": True,
        "primary_promotion_metric": False,
        "probabilities_must_sum_to_one": False,
        "utility_definition": f"P(|Y-c|<={tau})",
        "binary_utility_brier_score": brier_score(flattened_labels, flattened_scores),
        "utility_ece": expected_calibration_error(
            flattened_labels, flattened_scores, bins=ece_bins
        ),
        "binary_utility_log_loss": log_loss(flattened_labels, flattened_scores),
        "candidate_rows": int(flattened_scores.size),
        "ece_bins": ece_bins,
    }


def not_applicable_utility_diagnostics() -> dict[str, Any]:
    """Stable diagnostic shape for point and exact-PMF routes."""

    return {
        "applicable": False,
        "diagnostic_only": True,
        "primary_promotion_metric": False,
        "probabilities_must_sum_to_one": False,
    }


def summarize_position_values(values: Sequence[float]) -> dict[str, float | int]:
    """Return deterministic descriptive statistics without assuming heterogeneity."""

    numeric = [float(value) for value in values]
    if not numeric or not all(math.isfinite(value) for value in numeric):
        raise ValueError("position summary requires non-empty finite values")
    return {
        "count": len(numeric),
        "mean": float(fmean(numeric)),
        "population_variance": float(pvariance(numeric)),
        "standard_deviation": float(pstdev(numeric)),
        "minimum": float(min(numeric)),
        "maximum": float(max(numeric)),
    }


def position_heterogeneity_policy() -> dict[str, Any]:
    """Record the non-assumption and gate for any future position-specific experiment."""

    return {
        "positions_assumed_different": False,
        "position_specific_models_or_calibration_promoted": False,
        "new_experiment_gate": {
            "requires_clean_development_oof": True,
            "requires_reproduced_heterogeneity": True,
        },
    }


def assess_development_improvement(
    *,
    candidate_model_id: str,
    reference_model_id: str,
    candidate_hit_at_1_mean: float,
    reference_hit_at_1_mean: float,
    candidate_worst_seed_hit_at_1: float,
    reference_worst_seed_hit_at_1: float,
    candidate_worst_fold_hit_at_1: float,
    reference_worst_fold_hit_at_1: float,
    paired_draw_evidence_retained: bool,
    material_deterioration_tolerance: float = WORST_CASE_MATERIAL_DETERIORATION_TOLERANCE,
    position_specific: bool = False,
    heterogeneity_reproduced_on_clean_development_oof: bool = False,
) -> dict[str, Any]:
    """Apply the frozen Accuracy-v2 development-improvement rule.

    This is intentionally not a production/deployment action.  Utility calibration scores are
    absent by design: they are diagnostic-only and cannot block a primary-metric improvement.
    """

    values = (
        candidate_hit_at_1_mean,
        reference_hit_at_1_mean,
        candidate_worst_seed_hit_at_1,
        reference_worst_seed_hit_at_1,
        candidate_worst_fold_hit_at_1,
        reference_worst_fold_hit_at_1,
        material_deterioration_tolerance,
    )
    if not all(math.isfinite(float(value)) for value in values):
        raise ValueError("development-promotion inputs must be finite")
    if material_deterioration_tolerance < 0.0:
        raise ValueError("material deterioration tolerance must be non-negative")

    delta = float(candidate_hit_at_1_mean - reference_hit_at_1_mean)
    worst_seed_delta = float(candidate_worst_seed_hit_at_1 - reference_worst_seed_hit_at_1)
    worst_fold_delta = float(candidate_worst_fold_hit_at_1 - reference_worst_fold_hit_at_1)
    strong_delta = delta >= STRONG_IMPROVEMENT_DELTA_HIT_AT_1 or math.isclose(
        delta,
        STRONG_IMPROVEMENT_DELTA_HIT_AT_1,
        abs_tol=1e-12,
    )
    gates = {
        "positive_mean_hit_at_1_delta": delta > 0.0,
        "worst_seed_not_materially_deteriorated": worst_seed_delta
        >= -material_deterioration_tolerance,
        "worst_fold_not_materially_deteriorated": worst_fold_delta
        >= -material_deterioration_tolerance,
        "paired_draw_evidence_retained": bool(paired_draw_evidence_retained),
        "position_specific_heterogeneity_reproduced": (
            not position_specific or bool(heterogeneity_reproduced_on_clean_development_oof)
        ),
    }
    development_improved = all(gates.values())
    return {
        "schema_version": "accuracy-v2-development-promotion-v1",
        "candidate_model_id": candidate_model_id,
        "reference_model_id": reference_model_id,
        "decision": "DEVELOPMENT_IMPROVED" if development_improved else "NOT_DEVELOPMENT_IMPROVED",
        "development_improved": development_improved,
        # This is an effect-size flag, not an override for the stability/evidence gates.
        "strong_improvement": strong_delta,
        "strong_development_improvement": development_improved and strong_delta,
        "delta_hit_at_1": delta,
        "worst_seed_delta_hit_at_1": worst_seed_delta,
        "worst_fold_delta_hit_at_1": worst_fold_delta,
        "material_deterioration_tolerance": material_deterioration_tolerance,
        "gates": gates,
        "primary_metric": "Hit@±1 mean",
        "utility_calibration_used_for_promotion": False,
        "position_specific": position_specific,
        "heterogeneity_reproduced_on_clean_development_oof": (
            heterogeneity_reproduced_on_clean_development_oof
        ),
        "stretch_target": {
            "hit_at_1": STRETCH_HIT_AT_1_TARGET,
            "is_development_acceptance_gate": False,
        },
        "automatic_promotion": False,
    }
