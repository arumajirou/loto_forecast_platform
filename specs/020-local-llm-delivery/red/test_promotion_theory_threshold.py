"""T-5252 (issue 505): sktime promotion gates use the theory-aware v2 hit threshold.

The fixed 0.90 Hit@±1 line is above the exact IID-null ceiling for every fair game, so a
normal model can never pass. The v2 policy (as introduced for sktime monitoring in T-5251)
requires a game name and derives the mean / worst-fold hit thresholds from that game's
IID-null ceiling instead of the hard-coded 0.90.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from loto.evaluation.theory_general import theoretical_bounds
from loto.sktime_campaign import promotion_gate
from loto.sktime_campaign.promotion_gate import (
    CandidateMetrics,
    MetricSummary,
    PromotionGateRequest,
    ProspectiveWindowEvidence,
)

GAME = "bingo5"
# Expected threshold comes from theory (the exact IID-null ceiling), never from a printed number.
CEILING = float(theoretical_bounds(GAME).within_tau_ceiling)
# A fair model sits at the ceiling, comfortably below the old fixed 0.90 line.
HIT = CEILING + 0.05


def _metrics(*, hit: float, mae: float = 0.40) -> CandidateMetrics:
    return CandidateMetrics(
        hit_at_1=MetricSummary(mean=hit, variance=0.0, worst=hit),
        all_position_hit_at_1=MetricSummary(mean=hit, variance=0.0, worst=hit),
        mae=MetricSummary(mean=mae, variance=0.0, worst=mae),
        mse=MetricSummary(mean=mae**2, variance=0.0, worst=mae**2),
        rmse=MetricSummary(mean=mae, variance=0.0, worst=mae),
    )


def _window(index: int, *, hit: float) -> ProspectiveWindowEvidence:
    start = 2000 + index * 10
    return ProspectiveWindowEvidence(
        window_id=f"window-{index}",
        monitor_bundle_sha256=f"{index + 1:064x}",
        prediction_lock_seal_sha256=f"{index + 101:064x}",
        actuals_source_sha256=f"{index + 201:064x}",
        sealed_at_utc=f"2026-08-{index + 1:02d}T00:00:00Z",
        revealed_at_utc=f"2026-08-{index + 1:02d}T01:00:00Z",
        draw_no=list(range(start, start + 1)),
        shadow_candidate_id="mean",
        integrity_status="PASS",
        drift_status="STABLE",
        recommendation="CONTINUE_SHADOW",
        shadow_metrics=_metrics(hit=hit),
        baseline_metrics={"last": _metrics(hit=hit - 0.01, mae=0.50)},
    )


def _request(tmp_path: Path, *, hit: float, policy: Any) -> PromotionGateRequest:
    return PromotionGateRequest(
        output_dir=str(tmp_path / "p6"),
        run_id="t5252",
        git_commit="abcdef1",
        code_sha256="1" * 64,
        config_sha256="2" * 64,
        shadow_candidate_id="mean",
        upstream_artifact_sha256={f"p{i}": f"{i}" * 64 for i in range(5)},
        holdout_reference_metrics=_metrics(hit=hit + 0.01),
        windows=[_window(index, hit=hit) for index in range(3)],
        policy=policy,
    )


def test_mean_and_worst_gates_use_the_game_ceiling(tmp_path: Path) -> None:
    policy = promotion_gate.PromotionPolicyV2(game=GAME)
    result = promotion_gate.run_promotion_gate(_request(tmp_path, hit=HIT, policy=policy))
    rules = {rule["rule_id"]: rule for rule in result["rule_evaluation"]}
    assert rules["WEIGHTED_HIT_AT_1_TARGET"]["threshold"] == pytest.approx(CEILING)
    assert rules["WEIGHTED_HIT_AT_1_TARGET"]["passed"] is True
    assert rules["WORST_WINDOW_HIT_AT_1_TARGET"]["threshold"] == pytest.approx(CEILING)
    assert rules["WORST_WINDOW_HIT_AT_1_TARGET"]["passed"] is True


def test_missing_game_name_is_an_error() -> None:
    with pytest.raises(ValueError):
        promotion_gate.PromotionPolicyV2()
