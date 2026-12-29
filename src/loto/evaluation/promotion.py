from __future__ import annotations

from dataclasses import dataclass

from loto.contracts import PromotionDecision


@dataclass(frozen=True)
class PromotionInputs:
    candidate_model_id: str
    champion_model_id: str
    hits_candidate: float
    hits_champion: float
    brier_candidate: float
    brier_champion: float
    logloss_candidate: float
    logloss_champion: float
    ece_candidate: float
    ece_champion: float
    fold_wins: int
    total_folds: int
    bootstrap_ci_low: float
    shadow_draws: int
    critical_failures: int = 0
    hit_at_1_candidate: float = 0.0
    hit_at_1_champion: float = 0.0
    hit_ci_low: float = 0.0
    multiplicity_significant: bool = False
    negative_control_clean: bool = False
    registered_margin: float = 0.0


def assess_promotion(i: PromotionInputs) -> PromotionDecision:
    hits_improvement = i.hits_candidate - i.hits_champion
    gates = {
        "no_critical_failures": i.critical_failures == 0,
        "hit_ci_positive": i.hit_ci_low > 0,
        "multiplicity_significant": i.multiplicity_significant,
        "negative_control_clean": i.negative_control_clean,
        "calibration_noninferior": (
            i.brier_candidate <= i.brier_champion * 1.02
            and i.ece_candidate <= i.ece_champion + 0.02
        ),
        "majority_fold_wins": i.fold_wins > i.total_folds / 2,
        "operational_minimum": i.shadow_draws >= 50,
        "registered_margin": (i.hit_at_1_candidate - i.hit_at_1_champion >= i.registered_margin),
    }
    decision = "PROMOTE_FORMAL" if all(gates.values()) else "CONTINUE_EVALUATION"
    reasons = [f"hits_improvement={hits_improvement:.4f}"]
    reasons.extend(f"{name}={value}" for name, value in gates.items())
    return PromotionDecision(
        candidate_model_id=i.candidate_model_id,
        champion_model_id=i.champion_model_id,
        decision=decision,
        reasons=reasons,
        gates=gates,
    )
