from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from loto.evaluation.accuracy_v2 import (
    BOOTSTRAP_CONFIDENCE_LEVEL,
    BOOTSTRAP_REPETITIONS,
    BOOTSTRAP_SEED,
    HISTORICAL_ARCHIVE_ID,
    assert_not_historical_evaluation_source,
    assess_development_improvement,
    direct_utility_diagnostics,
    historical_prior_policy,
    paired_abc_draw_statistics,
)
from loto.evaluation.feature_factory import FEATURE_DEFINITIONS, feature_identities_payload


def test_historical_archive_is_fail_closed_for_evaluation_roles() -> None:
    policy = historical_prior_policy()
    assert policy["allowed_use"] == "HYPOTHESIS_GENERATION_ONLY"
    assert "OOF" in policy["forbidden_uses"]
    with pytest.raises(ValueError, match="hypothesis-generation evidence only"):
        assert_not_historical_evaluation_source((HISTORICAL_ARCHIVE_ID,))
    assert_not_historical_evaluation_source(("numbers4-clean-development-20260814",))


def test_frozen_feature_groups_are_complete_and_match_checked_in_identity_file() -> None:
    payload = feature_identities_payload()
    groups = payload["feature_groups"]
    assert tuple(groups) == (
        "G1_frequency",
        "G2_gap",
        "G3_distance_within_tau",
        "G4_transition",
        "G5_cross_position",
    )
    grouped = [name for names in groups.values() for name in names]
    assert len(grouped) == len(set(grouped)) == len(FEATURE_DEFINITIONS)
    assert set(grouped) == {feature.name for feature in FEATURE_DEFINITIONS}
    assert payload["selection_policy"]["outer_oof_feature_selection"] == "FORBIDDEN"
    assert payload["selection_policy"]["subset_selection"] == "INNER_TRAIN_OOF_ONLY_IF_IMPLEMENTED"

    checked_in = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "configs/evaluation/accuracy_v2_feature_identities.json"
        ).read_text(encoding="utf-8")
    )
    assert checked_in["feature_groups"] == groups


def test_paired_abc_bootstrap_clusters_all_positions_by_draw() -> None:
    actual = np.zeros((6, 4), dtype=float)
    arm_a = np.full((2, 6, 4), 3.0)  # every position misses Hit@±1
    arm_b = np.full((2, 6, 4), 1.0)  # every position hits Hit@±1
    arm_c = np.zeros((2, 6, 4), dtype=float)

    first = paired_abc_draw_statistics(actual, {"A": arm_a, "B": arm_b, "C": arm_c})
    second = paired_abc_draw_statistics(actual, {"A": arm_a, "B": arm_b, "C": arm_c})

    assert first == second
    assert first["status"] == "RETAINED"
    assert set(first["comparisons"]) == {"B-A", "C-A", "C-B"}
    comparison = first["comparisons"]["B-A"]
    assert comparison["bootstrap_unit"] == "DRAW"
    assert comparison["positions_kept_together"] == 4
    assert comparison["seed_count_per_arm"] == 2
    assert comparison["draw_count"] == 6
    assert comparison["repetitions"] == BOOTSTRAP_REPETITIONS
    assert comparison["seed"] == BOOTSTRAP_SEED
    assert comparison["confidence_level"] == BOOTSTRAP_CONFIDENCE_LEVEL
    assert comparison["delta_hit_at_1"] == pytest.approx(1.0)
    assert comparison["ci_lower"] == pytest.approx(1.0)
    assert comparison["ci_upper"] == pytest.approx(1.0)


def test_direct_utility_diagnostics_are_binary_and_do_not_normalize_rows() -> None:
    actual = np.asarray([[0, 5, 9, 2]], dtype=float)
    q = np.full((1, 4, 10), 0.2, dtype=float)  # each q row sums to 2.0, deliberately valid
    diagnostics = direct_utility_diagnostics(
        actual,
        q,
        value_min=0,
        value_max=9,
        tau=1,
    )

    assert diagnostics["applicable"] is True
    assert diagnostics["diagnostic_only"] is True
    assert diagnostics["primary_promotion_metric"] is False
    assert diagnostics["probabilities_must_sum_to_one"] is False
    assert diagnostics["candidate_rows"] == 40
    assert 0.0 <= diagnostics["binary_utility_brier_score"] <= 1.0
    assert 0.0 <= diagnostics["utility_ece"] <= 1.0
    assert diagnostics["binary_utility_log_loss"] > 0.0


def test_development_improvement_requires_delta_stability_and_draw_evidence() -> None:
    strong = assess_development_improvement(
        candidate_model_id="C",
        reference_model_id="A",
        candidate_hit_at_1_mean=0.62,
        reference_hit_at_1_mean=0.60,
        candidate_worst_seed_hit_at_1=0.55,
        reference_worst_seed_hit_at_1=0.55,
        candidate_worst_fold_hit_at_1=0.50,
        reference_worst_fold_hit_at_1=0.50,
        paired_draw_evidence_retained=True,
    )
    assert strong["decision"] == "DEVELOPMENT_IMPROVED"
    assert strong["strong_improvement"] is True
    assert strong["strong_development_improvement"] is True
    assert strong["stretch_target"]["is_development_acceptance_gate"] is False
    assert strong["automatic_promotion"] is False

    rejected = assess_development_improvement(
        candidate_model_id="B",
        reference_model_id="A",
        candidate_hit_at_1_mean=0.90,
        reference_hit_at_1_mean=0.90,
        candidate_worst_seed_hit_at_1=0.80,
        reference_worst_seed_hit_at_1=0.81,
        candidate_worst_fold_hit_at_1=0.80,
        reference_worst_fold_hit_at_1=0.80,
        paired_draw_evidence_retained=False,
    )
    assert rejected["decision"] == "NOT_DEVELOPMENT_IMPROVED"
    assert rejected["gates"]["positive_mean_hit_at_1_delta"] is False
    assert rejected["gates"]["paired_draw_evidence_retained"] is False

    position_specific = assess_development_improvement(
        candidate_model_id="position-C",
        reference_model_id="A",
        candidate_hit_at_1_mean=0.61,
        reference_hit_at_1_mean=0.60,
        candidate_worst_seed_hit_at_1=0.55,
        reference_worst_seed_hit_at_1=0.55,
        candidate_worst_fold_hit_at_1=0.50,
        reference_worst_fold_hit_at_1=0.50,
        paired_draw_evidence_retained=True,
        position_specific=True,
        heterogeneity_reproduced_on_clean_development_oof=False,
    )
    assert position_specific["decision"] == "NOT_DEVELOPMENT_IMPROVED"
    assert position_specific["gates"]["position_specific_heterogeneity_reproduced"] is False
