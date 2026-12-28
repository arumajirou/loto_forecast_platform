"""T-5251 (issue 505): v2 sktime monitoring is theory-aware; v1 records stay readable."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from loto.sktime_campaign.prospective import (
    DriftPolicy,
    DriftPolicyV2,
    ModelPredictor,
    ObservedHistory,
    ProspectiveActuals,
    ProspectiveMonitoringRequest,
    ProspectiveRequest,
    monitor_prospective,
    run_prospective_lock,
)
from loto.sktime_campaign.protocol import SmokeModelId

GAME = "numbers3"
DRAW_NO: list[int] = list(range(1031, 1051))
POSITIONS: list[str] = ["N1", "N2", "N3"]
REFERENCE: dict[str, Any] = {
    "hit_at_1": {"mean": 0.3, "variance": 0.0, "worst": 0.3},
    "mae": {"mean": 3.0, "variance": 0.0, "worst": 3.0},
}
# 30 cells: 9 inside {3, 4, 5} (hit for constant 4), 21 outside -> hit_at_1 = 9/30 = 0.3.
FAIR_ACTUALS: list[list[float]] = (
    [[3.0, 4.0, 5.0]] * 3 + [[0.0, 1.0, 6.0], [7.0, 8.0, 9.0]] * 3 + [[0.0, 1.0, 6.0]]
) * 2


def make_request() -> ProspectiveRequest:
    history = ObservedHistory(
        game_id="numbers3-synthetic-contract",
        draw_no=list(range(1001, 1031)),
        position_names=POSITIONS,
        values=[[float(i % 10), float((i + 1) % 10), float((i + 2) % 10)] for i in range(30)],
        legal_min=[0, 0, 0],
        legal_max=[9, 9, 9],
    )
    return ProspectiveRequest(
        output_dir="/tmp/p5-theory-test",
        run_id="p5-theory-test",
        git_commit="abcdef1",
        code_sha256="1" * 64,
        config_sha256="2" * 64,
        p4_artifact_sha256="3" * 64,
        p4_selected_oof_candidate_id="naive_last",
        p4_promotion_status="NOT_PROMOTED",
        history=history,
        prospective_draw_no=DRAW_NO,
        max_workers=8,
    )


def make_predictor(copy_actuals: bool) -> ModelPredictor:
    def predict(
        model_id: SmokeModelId,
        history: np.ndarray,
        horizon: int,
        request: ProspectiveRequest,
    ) -> dict[str, Any]:
        del history, request
        if model_id.value == "naive_last":
            if copy_actuals:
                raw = np.asarray(FAIR_ACTUALS, dtype=float)
            else:
                raw = np.full((horizon, len(POSITIONS)), 4.0)
        else:
            raw = np.zeros((horizon, len(POSITIONS)), dtype=float)
        return {
            "candidate_kind": "sktime",
            "candidate_id": model_id.value,
            "status": "PASS",
            "raw_predictions": raw[:horizon].tolist(),
        }

    return predict


def make_lock(copy_actuals: bool) -> dict[str, Any]:
    return run_prospective_lock(
        make_request(),
        sealed_at_utc="2026-08-05T00:00:00Z",
        model_predictor=make_predictor(copy_actuals),
    )["prediction_lock"]


def make_monitor_request(
    lock: dict[str, Any],
    *,
    policy: DriftPolicy | DriftPolicyV2,
    schema_version: str = "1.0",
) -> ProspectiveMonitoringRequest:
    actuals = ProspectiveActuals(
        game_id="numbers3-synthetic-contract",
        revealed_at_utc="2026-08-05T00:00:01Z",
        source_id="synthetic-contract",
        source_sha256="4" * 64,
        draw_no=DRAW_NO,
        position_names=POSITIONS,
        values=[list(row) for row in FAIR_ACTUALS],
    )
    return ProspectiveMonitoringRequest(
        schema_version=schema_version,
        run_id="p5-theory-monitor",
        prediction_lock=lock,
        actuals=actuals,
        holdout_reference_metrics=REFERENCE,
        policy=policy,
    )


def test_best_constant_forecaster_is_not_critical_under_v2_policy() -> None:
    lock = make_lock(copy_actuals=False)
    v1 = monitor_prospective(make_monitor_request(lock, policy=DriftPolicy()))
    assert v1["drift_status"] == "CRITICAL"
    assert any(alert["code"] == "HIT_AT_1_BELOW_TARGET" for alert in v1["alerts"])
    v2 = monitor_prospective(
        make_monitor_request(lock, policy=DriftPolicyV2(game=GAME), schema_version="2.0")
    )
    assert v2["drift_status"] == "STABLE"
    assert not any(alert["code"] == "HIT_AT_1_BELOW_TARGET" for alert in v2["alerts"])


def test_above_ceiling_result_is_flagged_for_leak_check() -> None:
    lock = make_lock(copy_actuals=True)
    result = monitor_prospective(
        make_monitor_request(lock, policy=DriftPolicyV2(game=GAME), schema_version="2.0")
    )
    assert result["drift_status"] == "SUSPICIOUS_ABOVE_CEILING"
    assert any(alert["code"] == "SUSPICIOUS_ABOVE_CEILING" for alert in result["alerts"])
    assert result["recommendation"] == "LEAK_CHECK_REQUIRED"
    assert result["automatic_promotion"] is False
    assert result["promotion_status"] == "NOT_PROMOTED"


def test_v2_run_rejects_v1_policy_while_v1_records_still_load() -> None:
    lock = make_lock(copy_actuals=False)
    saved = monitor_prospective(make_monitor_request(lock, policy=DriftPolicy()))
    assert saved["schema_version"] == "1.0"
    assert saved["drift_status"] == "CRITICAL"
    with pytest.raises(ValidationError, match="DriftPolicyV2"):
        make_monitor_request(lock, policy=DriftPolicy(), schema_version="2.0")
    with pytest.raises(ValidationError):
        DriftPolicyV2()
