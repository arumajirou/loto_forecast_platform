"""T-5009 (issue 480): candidate selection rounds forecasts half up, clipping stays."""

from __future__ import annotations

import numpy as np
import pandas as pd

from loto.auto_campaign.accuracy import _candidate_position_metrics, _score_vector
from loto.auto_campaign.metrics import prediction_variants
from loto.auto_campaign.prospective_scoring_metrics import _matrix_variants


def _candidate_frame(predictions: list[float], actuals: list[float]) -> pd.DataFrame:
    count = len(predictions)
    return pd.DataFrame(
        {
            "candidate_id": ["cand"] * count,
            "model_name": ["model"] * count,
            "track": ["u_shared"] * count,
            "task_position": [0] * count,
            "unique_id": [f"u{i}" for i in range(count)],
            "origin": list(range(count)),
            "seed": [1] * count,
            "actual": actuals,
            "prediction": predictions,
        }
    )


def test_candidate_position_metrics_rounds_half_up() -> None:
    # now: fail -- np.rint(2.5) = 2.0 gives hit_pm1 0.0 and mae 2.0; half-up 3 gives 1.0/1.0
    frame = _candidate_frame([2.5, 2.5, 2.5], [4.0, 4.0, 4.0])
    row = _candidate_position_metrics(frame).iloc[0]
    assert row["hit_pm1"] == 1.0
    assert row["mae"] == 1.0


def test_candidate_position_metrics_rounded_unique_counts_distinct_half_up() -> None:
    # now: fail -- np.rint maps 1.5 and 2.5 both to 2.0 (rounded_unique 1); half-up gives 2 and 3
    frame = _candidate_frame([1.5, 2.5], [4.0, 4.0])
    row = _candidate_position_metrics(frame).iloc[0]
    assert row["rounded_unique"] == 2
    assert row["unique_ratio"] == 1.0


def test_prediction_variants_rounds_half_up_and_clips() -> None:
    # now: pass
    variants = prediction_variants(np.array([2.5, 40.0, -3.0]))
    assert variants["rounded"].tolist() == [3.0, 31.0, 1.0]
    assert variants["raw"].tolist() == [2.5, 40.0, -3.0]


def test_score_vector_mae_is_zero_after_rounding_and_clipping() -> None:
    # now: pass -- 35 clips to 31 and -3 clips to 1, so both errors are exactly 0
    high = _score_vector(np.array([31.0]), np.array([35.0]))
    low = _score_vector(np.array([1.0]), np.array([-3.0]))
    assert high["mae"] == 0.0
    assert high["hit_pm1"] == 1.0
    assert low["mae"] == 0.0
    assert low["hit_pm1"] == 1.0


def test_matrix_variants_rounds_half_up_and_clips() -> None:
    # now: pass
    variants = _matrix_variants(np.array([[2.5, 40.0, -3.0]]), complete=False)
    assert variants["rounded"].tolist() == [[3.0, 31.0, 1.0]]
    assert "reconciled" not in variants
