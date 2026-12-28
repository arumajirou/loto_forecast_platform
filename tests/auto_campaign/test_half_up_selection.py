"""T-5008 (issue 480): half-up rounding in the auto campaign selection."""

from __future__ import annotations

import numpy as np
import pandas as pd

from loto.auto_campaign.accuracy import _score_vector
from loto.auto_campaign.metrics import score_vector
from loto.auto_campaign.prospective_scoring_metrics import _score_candidates

NUMBER_COLUMNS: list[str] = ["P1", "P2", "P3", "P4", "P5"]
PREDICTIONS: list[float] = [2.5, 8.0, 13.0, 23.0, 31.0]
ACTUALS: list[float] = [4.0, 8.0, 13.0, 23.0, 31.0]


def _actuals() -> pd.DataFrame:
    row: dict[str, object] = {"draw_id": "D4", "draw_index": 4}
    for column, value in zip(NUMBER_COLUMNS, ACTUALS, strict=True):
        row[column] = value
    return pd.DataFrame([row])


def _candidate() -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for unique_id, prediction in zip(NUMBER_COLUMNS, PREDICTIONS, strict=True):
        rows.append(
            {
                "candidate_id": "candidate-1",
                "task_path": "task-1",
                "source_type": "model",
                "model_name": "AutoTFT",
                "baseline_name": None,
                "track": "u_shared",
                "position": None,
                "seed": 1,
                "backend": "ray",
                "config_index": None,
                "ds": 4,
                "unique_id": unique_id,
                "prediction": prediction,
            }
        )
    return pd.DataFrame(rows)


def test_half_up_is_a_hit_in_all_three_scorers() -> None:
    # Case 1: 2.5 rounds half-up to 3, and |3 - 4| = 1, so it is a hit.
    actual = np.array([4.0])
    predicted = np.array([2.5])

    accuracy_metrics = _score_vector(actual, predicted)
    assert accuracy_metrics["hit_pm1"] == 1.0

    metrics_result = score_vector(actual, predicted)
    assert metrics_result["hit_pm1"] == 1.0

    _, _, scored = _score_candidates(
        _candidate(),
        _actuals(),
        number_columns=NUMBER_COLUMNS,
        expected_ds=[4],
    )
    rounded = scored[(scored["variant"] == "rounded") & (scored["unique_id"] == "P1")]
    assert bool(rounded.iloc[0]["hit_pm1"]) is True


def test_out_of_range_prediction_is_still_clipped() -> None:
    # Case 2: a prediction above the range is clipped to 31 and counts as a hit.
    actual = np.array([31.0])
    predicted = np.array([35.0])
    metrics = _score_vector(actual, predicted)
    assert metrics["hit_pm1"] == 1.0
