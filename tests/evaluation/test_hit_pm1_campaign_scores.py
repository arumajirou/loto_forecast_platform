"""T-5003 (issue 480): campaign and runtime scorers share the integer hit rule."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from loto.auto_campaign.metrics import score_draw_matrix, score_vector
from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_lifecycle import RuntimePrediction
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.evaluation.runtime_scoring import score_sealed_series, seal_runtime_prediction
from loto.statsforecast.metrics import evaluate_prediction_frame, regression_metrics

ACTUAL = np.array([[1.0, 4.0], [3.0, 2.0]])
WHOLE = np.array([[2.0, 3.0], [2.0, 3.0]])
MOVED = WHOLE + 0.3
STAGES = ("DESCRIBED", "LOADED", "FITTED", "PREDICTED", "VALIDATED", "UNLOADED")


def _runtime_score(tmp_path: Path, predicted: tuple[float, float]) -> dict[str, float]:
    manifest = RuntimeManifest(
        game="mini",
        series_id="n1",
        model_id="fixture",
        model_revision="a" * 40,
        dataset=IdentityRef(identity="fixture", sha256="b" * 64),
        protocol_hash="c" * 64,
        feature_hash="d" * 64,
        environment_hash="e" * 64,
        parameter_hash="f" * 64,
        git_commit="1" * 40,
        mode="univariate",
        fold_id="fold-1",
        seed=42,
        train_start=0,
        train_end=3,
        test_start=3,
        horizon=2,
        development_rows=5,
        device="cpu",
        cpu_count=1,
        gpu_count=0,
        wall_time_seconds=60,
    )
    sealed = seal_runtime_prediction(tmp_path, manifest, RuntimePrediction(predicted, STAGES))
    return score_sealed_series(manifest, sealed, lambda _: np.array([1.0, 4.0]))


def test_auto_campaign_hits_ignore_the_fraction_but_mae_does_not() -> None:
    whole, moved = score_draw_matrix(ACTUAL, WHOLE), score_draw_matrix(ACTUAL, MOVED)
    assert whole["hit_pm1"] == moved["hit_pm1"] == 1.0
    assert whole["all_positions_hit_pm1"] == moved["all_positions_hit_pm1"] == 1.0
    assert whole["mae"] == pytest.approx(1.0)
    assert moved["mae"] == pytest.approx(np.abs(MOVED - ACTUAL).mean())


def test_auto_campaign_exact_hit_still_compares_raw_values() -> None:
    assert score_vector(ACTUAL, ACTUAL + 0.3)["exact_hit"] == 0.0


def test_statsforecast_hits_ignore_the_fraction_but_mse_does_not() -> None:
    whole, moved = regression_metrics(ACTUAL, WHOLE), regression_metrics(ACTUAL, MOVED)
    assert whole["hit_at_pm1"] == moved["hit_at_pm1"] == 1.0
    assert moved["mse"] == pytest.approx(np.square(MOVED - ACTUAL).mean())


def test_statsforecast_all_position_hit_uses_the_same_rule() -> None:
    frame = pd.DataFrame(
        {
            "unique_id": ["n1", "n2", "n1", "n2"],
            "ds": [1, 1, 2, 2],
            "actual": ACTUAL.ravel(),
            "prediction": MOVED.ravel(),
        }
    )
    result = evaluate_prediction_frame(frame)
    assert result["hit_at_pm1"] == 1.0
    assert result["all_position_hit_at_pm1"] == 1.0


def test_runtime_scorer_uses_the_same_rule(tmp_path: Path) -> None:
    moved = _runtime_score(tmp_path, (2.3, 3.3))
    assert moved["hit_at_1"] == 1.0
    assert moved["mae"] == pytest.approx(1.0)


def test_all_scorers_round_half_up(tmp_path: Path) -> None:
    actual, predicted = np.array([1.0, 4.0]), np.array([2.5, 2.5])  # both become 3
    assert score_vector(actual, predicted)["hit_pm1"] == 0.5
    assert regression_metrics(actual, predicted)["hit_at_pm1"] == 0.5
    assert _runtime_score(tmp_path, (2.5, 2.5))["hit_at_1"] == 0.5
