from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_lifecycle import execute_series
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.evaluation.runtime_neural_adapter import NEURAL_ROUTES, NeuralSeriesRuntime
from loto.evaluation.runtime_registry import build_series_runtime


@pytest.mark.parametrize("model_id", sorted(NEURAL_ROUTES))
def test_neural_cpu_route(model_id, monkeypatch):
    pytest.importorskip("neuralforecast")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    adapter = NeuralSeriesRuntime(model_id, "a" * 40, input_size=16, max_steps=1)
    assert build_series_runtime(model_id, "a" * 40).describe().model_id == model_id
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
        train_end=64,
        test_start=64,
        horizon=1,
        development_rows=65,
        device="cpu",
        cpu_count=1,
        gpu_count=0,
        wall_time_seconds=120,
    )
    result = execute_series(request, adapter, 10 + np.sin(np.arange(64) / 3))
    assert len(result.values) == 1
    assert np.isfinite(result.values).all()
    assert adapter._runtime is None


@pytest.mark.parametrize("model_id", ["nf-tsmixer", "nf-itransformer", "nf-auto-lstm"])
def test_unsupported_neural_route(model_id):
    with pytest.raises(ValueError):
        NeuralSeriesRuntime(model_id, "a" * 40)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"input_size": 0},
        {"input_size": True},
        {"max_steps": 0},
        {"max_steps": 201},
    ],
)
def test_invalid_training_budget(kwargs):
    with pytest.raises(ValueError):
        NeuralSeriesRuntime("nf-dlinear", "a" * 40, **kwargs)
