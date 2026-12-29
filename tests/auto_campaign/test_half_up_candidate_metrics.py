"""T-5009 (issue 480): half-up rounding in auto campaign candidate metrics."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from loto.auto_campaign.accuracy import _candidate_position_metrics, _score_vector
from loto.auto_campaign.metrics import prediction_variants
from loto.auto_campaign.prospective_scoring_metrics import _matrix_variants


def _candidate_frame(
    points: list[tuple[int, float, float]],
    *,
    unique_id: str = "P1",
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for origin, prediction, actual in points:
        rows.append(
            {
                "candidate_id": "cand-1",
                "model_name": "AutoTFT",
                "track": "u_shared",
                "task_position": None,
                "unique_id": unique_id,
                "origin": origin,
                "seed": 1,
                "actual": actual,
                "prediction": prediction,
            }
        )
    return pd.DataFrame(rows)


def test_candidate_position_metrics_round_half_up_for_hits_and_mae() -> None:
    # Case 1: 2.5 rounds half-up to 3, |3 - 4| = 1, so a hit with mae 1.
    frame = _candidate_frame([(1, 2.5, 4.0), (2, 2.5, 4.0)])
    result = _candidate_position_metrics(frame)
    assert len(result) == 1
    assert result.iloc[0]["hit_pm1"] == pytest.approx(1.0)
    assert result.iloc[0]["mae"] == pytest.approx(1.0)


def test_candidate_position_metrics_rounded_unique_counts_half_up_distinct() -> None:
    # Case 2: 1.5 -> 2 and 2.5 -> 3 are distinct, so rounded_unique is 2.
    frame = _candidate_frame([(1, 1.5, 10.0), (2, 2.5, 10.0)])
    result = _candidate_position_metrics(frame)
    assert len(result) == 1
    assert result.iloc[0]["points"] == 2
    assert result.iloc[0]["rounded_unique"] == 2


def test_prediction_variants_round_half_up_and_clip() -> None:
    # Case 3: 2.5 -> 3, 40 clips to 31, -3 clips to 1.
    variants = prediction_variants(np.array([2.5, 40.0, -3.0]))
    np.testing.assert_array_equal(variants["rounded"], [3.0, 31.0, 1.0])


def test_score_vector_mae_is_zero_after_round_and_clip() -> None:
    # Case 4: 35 clips to 31 and -3 clips to 1, both exact matches.
    high = _score_vector(np.array([31.0]), np.array([35.0]))
    low = _score_vector(np.array([1.0]), np.array([-3.0]))
    assert high["mae"] == pytest.approx(0.0)
    assert low["mae"] == pytest.approx(0.0)


def test_matrix_variants_round_half_up_and_clip() -> None:
    # Case 5: one row, 2.5 -> 3, 40 -> 31, -3 -> 1.
    matrix = np.array([[2.5, 40.0, -3.0]])
    variants = _matrix_variants(matrix, complete=False)
    np.testing.assert_array_equal(variants["rounded"], [[3.0, 31.0, 1.0]])
