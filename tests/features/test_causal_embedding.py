from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from loto.features.causal_embedding import (
    FoldWindowEncoder,
    calendar_embedding,
    register_calendar,
)
from loto.features.registry import FeatureRegistry


def fixture_series() -> np.ndarray:
    return np.random.default_rng(42).normal(size=80)


def fit(values: np.ndarray) -> FoldWindowEncoder:
    return FoldWindowEncoder.fit(
        values,
        series_id="mini/n1/raw",
        fold_id="fold-1",
        train_end=40,
        window=8,
        dimensions=3,
    )


def encode(encoder: FoldWindowEncoder, values: np.ndarray) -> np.ndarray:
    return encoder.encode(
        values,
        series_id="mini/n1/raw",
        fold_id="fold-1",
        target_index=45,
    )


def test_encoder_is_holdout_invariant() -> None:
    values = fixture_series()
    encoder = fit(values)
    before = encode(encoder, values)
    values[45:] = np.nan
    assert fit(values).revision == encoder.revision
    np.testing.assert_array_equal(encode(encoder, values), before)
    assert before.shape == (3,)
    assert np.isfinite(before).all()


@pytest.mark.parametrize(
    "series,fold,target",
    [
        ("loto6/n1/raw", "fold-1", 45),
        ("mini/n1/raw", "fold-2", 45),
        ("mini/n1/raw", "fold-1", 39),
    ],
)
def test_encoder_rejects_wrong_context(series: str, fold: str, target: int) -> None:
    values = fixture_series()
    with pytest.raises(ValueError):
        fit(values).encode(values, series_id=series, fold_id=fold, target_index=target)


def test_encoder_rejects_revised_training_data() -> None:
    values = fixture_series()
    encoder = fit(values)
    values[0] += 1
    with pytest.raises(ValueError, match="training prefix changed"):
        encode(encoder, values)


def test_encoder_rejects_rank_deficiency() -> None:
    with pytest.raises(ValueError, match="numerical rank"):
        fit(np.ones(80))


def test_registry_contains_encoder_revision() -> None:
    encoder = fit(fixture_series())
    registry = FeatureRegistry()
    encoder.register(registry)
    assert len(registry.names()) == 3
    assert registry.get("y_pca_0").version == encoder.revision
    assert registry.get("y_pca_0").fit_required


def test_calendar_uses_japan_date_and_registered_columns() -> None:
    target = pd.Timestamp("2026-01-04T15:00:00Z")  # Monday in Japan
    origin = pd.Timestamp("2026-01-03T00:00:00Z")
    result = calendar_embedding(target, origin=origin, schedule_available_at=origin)
    assert result["ds_weekday_sin"] == 0
    assert result["ds_weekday_cos"] == 1
    registry = FeatureRegistry()
    register_calendar(registry)
    assert set(registry.names()) == set(result)


@pytest.mark.parametrize("case", ["naive", "late", "past"])
def test_calendar_rejects_invalid_provenance(case: str) -> None:
    origin = pd.Timestamp("2026-01-03T00:00:00Z")
    target = origin + pd.Timedelta(days=1)
    available = origin
    if case == "naive":
        target = target.tz_localize(None)
    elif case == "late":
        available += pd.Timedelta(seconds=1)
    else:
        target = origin
    with pytest.raises(ValueError):
        calendar_embedding(target, origin=origin, schedule_available_at=available)
