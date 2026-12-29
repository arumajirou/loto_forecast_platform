"""T-5102 (issue 490): assess_promotion enforces every promotion condition."""

from __future__ import annotations

from typing import Any

import pytest

from loto.evaluation.promotion import PromotionInputs, assess_promotion


def passing_inputs(**overrides: Any) -> PromotionInputs:
    base: dict[str, Any] = dict(
        candidate_model_id="candidate",
        champion_model_id="champion",
        hit_at_1_candidate=0.40,
        hit_at_1_champion=0.30,
        hit_ci_low=0.02,
        multiplicity_significant=True,
        negative_control_clean=True,
        registered_margin=0.05,
        hits_candidate=1.55,
        hits_champion=1.35,
        brier_candidate=0.150,
        brier_champion=0.151,
        logloss_candidate=0.49,
        logloss_champion=0.50,
        ece_candidate=0.03,
        ece_champion=0.03,
        fold_wins=4,
        total_folds=6,
        bootstrap_ci_low=0.01,
        shadow_draws=50,
        critical_failures=0,
    )
    base.update(overrides)
    return PromotionInputs(**base)


@pytest.mark.parametrize(
    ("overrides", "gate"),
    [
        ({"hit_ci_low": -0.01}, "hit_ci_positive"),
        ({"multiplicity_significant": False}, "multiplicity_significant"),
        ({"negative_control_clean": False}, "negative_control_clean"),
        ({"ece_candidate": 0.10}, "calibration_noninferior"),
        ({"fold_wins": 3}, "majority_fold_wins"),
        ({"shadow_draws": 10}, "operational_minimum"),
        ({"registered_margin": 0.50}, "registered_margin"),
    ],
)
def test_each_condition_alone_blocks_promotion(overrides: dict[str, Any], gate: str) -> None:
    decision = assess_promotion(passing_inputs(**overrides))
    assert decision.decision == "CONTINUE_EVALUATION"
    assert decision.gates[gate] is False


def test_model_equal_to_best_constant_is_not_promoted() -> None:
    decision = assess_promotion(
        PromotionInputs(
            candidate_model_id="candidate",
            champion_model_id="champion",
            hits_candidate=1.35,
            hits_champion=1.35,
            brier_candidate=0.150,
            brier_champion=0.151,
            logloss_candidate=0.49,
            logloss_champion=0.50,
            ece_candidate=0.03,
            ece_champion=0.03,
            fold_wins=4,
            total_folds=6,
            bootstrap_ci_low=0.01,
            shadow_draws=50,
            critical_failures=0,
        )
    )
    assert decision.decision == "CONTINUE_EVALUATION"
