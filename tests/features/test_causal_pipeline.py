from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from loto.features.causal_pipeline import build_causal_window_batch
from loto.features.causal_window import WindowFeatureConfig
from loto.features.registry import FeatureRegistry
from loto.models.forecast_input import ForecastInput


def source() -> pd.DataFrame:
    ds = pd.date_range("2025-01-01", periods=30, tz="UTC")
    return pd.DataFrame(
        {
            "ds": ds,
            "y": np.arange(30, dtype=float),
            "available_at": ds,
            "origin": ds - pd.Timedelta(hours=1),
        }
    )


def batch(frame: pd.DataFrame):
    registry = FeatureRegistry()
    result = build_causal_window_batch(
        frame,
        series_id=("mini", "n1", "raw"),
        registry=registry,
        config=WindowFeatureConfig(),
        start=16,
        stop=24,
    )
    return registry, result


def test_batch_connects_to_strict_forecast_input() -> None:
    registry, result = batch(source())
    inp = ForecastInput.build(
        history=result.targets,
        registry=registry,
        target_columns=("y",),
        historical_exogenous=result.features,
        cutoff_time=result.row_origins[-1],
        strict=True,
        availability_evidence=result.evidence,
        historical_origins=result.row_origins,
    )
    assert inp.historical_exogenous is not None
    assert inp.historical_exogenous.shape == (8, 13)
    assert inp.historical_exogenous.lag_1.tolist() == list(range(15, 23))


def test_future_change_does_not_change_batch() -> None:
    frame = source()
    _, before = batch(frame)
    frame.loc[24:, "y"] = np.nan
    _, after = batch(frame)
    pd.testing.assert_frame_equal(before.features, after.features)
    assert before.source_hash == after.source_hash


def test_late_observation_rejected() -> None:
    frame = source()
    frame.loc[15, "available_at"] = frame.loc[16, "ds"]
    with pytest.raises(ValueError, match="unavailable"):
        batch(frame)


def test_row_origin_rejects_late_feature_even_before_global_cutoff() -> None:
    registry, result = batch(source())
    evidence = result.evidence.copy()
    evidence.loc[0, "available_at"] = result.row_origins[1]
    with pytest.raises(ValueError, match="future feature"):
        ForecastInput.build(
            history=result.targets,
            registry=registry,
            target_columns=("y",),
            historical_exogenous=result.features,
            cutoff_time=result.row_origins[-1],
            strict=True,
            availability_evidence=evidence,
            historical_origins=result.row_origins,
        )


@pytest.mark.parametrize("case", ["duplicate", "reverse", "naive"])
def test_bad_timestamps(case: str) -> None:
    frame = source()
    if case == "duplicate":
        frame.loc[1, "ds"] = frame.loc[0, "ds"]
    elif case == "reverse":
        frame = frame.iloc[::-1]
    else:
        frame["origin"] = frame.origin.dt.tz_localize(None)
    with pytest.raises(ValueError):
        batch(frame)
