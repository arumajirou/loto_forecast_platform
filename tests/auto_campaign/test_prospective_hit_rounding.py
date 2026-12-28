"""T-5007 (issue 480): per-row hit flags use the integer rule."""

from __future__ import annotations

import pandas as pd
import pytest

from loto.auto_campaign.prospective_scoring_metrics import _score_candidates

NUMBER_COLUMNS: list[str] = ["P1", "P2", "P3", "P4", "P5"]
PREDICTIONS: list[float] = [2.3, 7.5, 13.0, 23.0, 31.0]
ACTUALS: list[float] = [1.0, 9.0, 13.0, 23.0, 31.0]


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


def _scored() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    return _score_candidates(
        _candidate(),
        _actuals(),
        number_columns=NUMBER_COLUMNS,
        expected_ds=[4],
    )


def test_raw_variant_flags_round_half_up() -> None:
    _, _, scored = _scored()
    raw = scored[scored["variant"].eq("raw")]
    flags = dict(zip(raw["unique_id"], raw["hit_pm1"].astype(bool), strict=True))
    assert flags["P1"] is True
    assert flags["P2"] is True


def test_flag_mean_matches_variant_rate() -> None:
    metrics, _, scored = _scored()
    rates = metrics.set_index("variant")["hit_pm1"].astype(float)
    means = scored.groupby("variant")["hit_pm1"].mean().astype(float)
    variants = sorted(rates.index)
    assert set(variants) == set(means.index)
    expected = [float(rates[name]) for name in variants]
    observed = [float(means[name]) for name in variants]
    assert observed == pytest.approx(expected)


def test_raw_prediction_and_error_are_preserved() -> None:
    _, _, scored = _scored()
    raw = scored[scored["variant"].eq("raw")]
    first = raw[raw["unique_id"].eq("P1")].iloc[0]
    second = raw[raw["unique_id"].eq("P2")].iloc[0]
    assert float(first["prediction"]) == pytest.approx(2.3)
    assert float(first["absolute_error"]) == pytest.approx(1.3)
    assert float(second["prediction"]) == pytest.approx(7.5)
    assert float(second["absolute_error"]) == pytest.approx(1.5)
