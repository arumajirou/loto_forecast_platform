from __future__ import annotations

import numpy as np
import pytest

from loto.features.causal_window import FoldScaler, WindowFeatureConfig
from loto.features.registry import FeatureRegistry


def test_future_mutation_cannot_change_features() -> None:
    config = WindowFeatureConfig()
    series = np.arange(40, dtype=float)
    original = config.extract(series, target_index=20)
    series[20:] = np.nan
    assert config.extract(series, target_index=20) == original
    assert original["lag_1"] == 19
    assert original["rolling_mean"] == 11.5


def test_constant_history() -> None:
    result = WindowFeatureConfig().extract(np.ones(20), target_index=16)
    assert result["rolling_std"] == 0
    assert result["last_frequency"] == 1
    assert result["empirical_entropy"] == 0
    assert result["haar_detail_energy"] == 0
    assert result["fft_power_1"] == 0


@pytest.mark.parametrize("target", [0, 15, 41])
def test_invalid_history_length(target: int) -> None:
    with pytest.raises(ValueError):
        WindowFeatureConfig().extract(np.arange(40), target_index=target)


def test_nonfinite_history_rejected() -> None:
    values = np.ones(20)
    values[0] = np.inf
    with pytest.raises(ValueError, match="nonfinite"):
        WindowFeatureConfig().extract(values, target_index=16)


def test_multivariate_input_rejected() -> None:
    with pytest.raises(ValueError, match="one real numeric series"):
        WindowFeatureConfig().extract(np.ones((20, 2)), target_index=16)


def test_registry_matches_generated_columns() -> None:
    config = WindowFeatureConfig()
    registry = FeatureRegistry()
    config.register(registry)
    result = config.extract(np.arange(20), target_index=16)
    assert set(registry.names()) == set(result)
    other = FeatureRegistry()
    WindowFeatureConfig(window=20).register(other)
    assert registry.manifest()["feature_set_hash"] != other.manifest()["feature_set_hash"]


def test_fold_fit_is_holdout_invariant() -> None:
    values = np.arange(40, dtype=float)
    original = FoldScaler.fit(values, fold_id="fold-a", train_end=20)
    values[20:] = 1e9
    assert FoldScaler.fit(values, fold_id="fold-a", train_end=20) == original
    scaled = original.transform(values, fold_id="fold-a", target_index=20)
    np.testing.assert_allclose(scaled.mean(), 0, atol=1e-12)
    np.testing.assert_allclose(scaled.std(), 1)


def test_scaler_rejects_wrong_fold_and_revised_train() -> None:
    values = np.arange(40, dtype=float)
    scaler = FoldScaler.fit(values, fold_id="fold-a", train_end=20)
    with pytest.raises(ValueError, match="fold or cutoff"):
        scaler.transform(values, fold_id="fold-b", target_index=20)
    with pytest.raises(ValueError, match="fold or cutoff"):
        scaler.transform(values, fold_id="fold-a", target_index=19)
    values[0] = -1
    with pytest.raises(ValueError, match="training prefix changed"):
        scaler.transform(values, fold_id="fold-a", target_index=20)
