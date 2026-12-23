from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_lifecycle import execute_series
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.evaluation.runtime_mlforecast_adapter import MLForecastSeriesRuntime
from loto.evaluation.runtime_registry import build_series_runtime, supported_runtime_ids


@pytest.mark.parametrize("model_id", supported_runtime_ids())
def test_registry_preserves_model_identity(model_id):
    first = build_series_runtime(model_id, "a" * 40)
    second = build_series_runtime(model_id, "a" * 40)
    assert first is not second
    assert first.describe().model_id == model_id


def test_unsupported_runtime():
    with pytest.raises(ValueError):
        build_series_runtime("unknown", "a" * 40)


@pytest.mark.parametrize("model_id", ["mlforecast-ridge", "mlforecast-lightgbm"])
def test_mlforecast_series(model_id, monkeypatch):
    pytest.importorskip("mlforecast.forecast")
    if model_id == "mlforecast-lightgbm":
        pytest.importorskip("lightgbm")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    adapter = MLForecastSeriesRuntime(model_id, "a" * 40)
    request = RuntimeManifest(
        game="mini",
        series_id="n1",
        model_id=model_id,
        model_revision="a" * 40,
        dataset=IdentityRef(identity="fixture", sha256="b" * 64),
        protocol_hash="c" * 64,
        feature_hash="d" * 64,
        environment_hash=adapter.environment_hash,
        parameter_hash=adapter.parameter_hash,
        git_commit="a" * 40,
        mode="univariate",
        fold_id="fold-1",
        seed=42,
        train_start=0,
        train_end=60,
        test_start=60,
        horizon=3,
        development_rows=63,
        device="cpu",
        cpu_count=1,
        gpu_count=0,
        wall_time_seconds=120,
    )
    result = execute_series(request, adapter, np.arange(60, dtype=float))
    assert len(result.values) == 3
    assert np.isfinite(result.values).all()
    assert adapter._runtime is None


@pytest.mark.parametrize("lags", [(), (0,), (True,), (2, 1), (1, 1)])
def test_invalid_lags(lags):
    with pytest.raises(ValueError):
        MLForecastSeriesRuntime("mlforecast-ridge", "a" * 40, lags=lags)
