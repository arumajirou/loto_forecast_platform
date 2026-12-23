from __future__ import annotations

import numpy as np
import pytest

# Import submodules in importorskip: tests/statsforecast and tests/mlforecast can
# shadow the top-level names as namespace packages when tests/ is on sys.path.
from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_lifecycle import execute_series
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.evaluation.runtime_stats_adapter import SUPPORTED, StatsSeriesRuntime


def request(adapter, **changes):
    return RuntimeManifest.model_validate(
        dict(
            game="mini",
            series_id="n1",
            model_id=adapter.spec.model_id,
            model_revision=adapter.revision,
            dataset=IdentityRef(identity="fixture", sha256="b" * 64),
            protocol_hash="c" * 64,
            feature_hash="d" * 64,
            environment_hash=adapter.environment_hash,
            parameter_hash=adapter.parameter_hash,
            git_commit=adapter.revision,
            mode="univariate",
            fold_id="fold-1",
            seed=42,
            train_start=0,
            train_end=60,
            test_start=60,
            horizon=3,
            development_rows=64,
            device="cpu",
            cpu_count=1,
            gpu_count=0,
            wall_time_seconds=120,
        )
        | changes
    )


@pytest.mark.parametrize("model_id", sorted(SUPPORTED))
def test_catalog_model_forecasts(model_id, monkeypatch):
    pytest.importorskip("statsforecast.models")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    adapter = StatsSeriesRuntime(model_id, "a" * 40)
    history = 10 + np.sin(np.arange(60) / 3) + np.arange(60) / 20
    result = execute_series(request(adapter), adapter, history)
    assert len(result.values) == 3
    assert np.isfinite(result.values).all()
    assert result.stages[-1] == "UNLOADED"
    assert adapter._runtime is None


@pytest.mark.parametrize("case", ["gap", "gpu_visible", "parameter_hash"])
def test_reject_invalid_conditions(case, monkeypatch):
    pytest.importorskip("statsforecast.models")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0" if case == "gpu_visible" else "")
    adapter = StatsSeriesRuntime("stats-naive", "a" * 40)
    changes = {"test_start": 61} if case == "gap" else {}
    if case == "parameter_hash":
        changes["parameter_hash"] = "0" * 64
    with pytest.raises(ValueError):
        execute_series(request(adapter, **changes), adapter, np.arange(60, dtype=float))
    assert adapter._runtime is None


def test_candidate_model_is_not_silently_routed():
    with pytest.raises(ValueError):
        StatsSeriesRuntime("stats-croston", "a" * 40)
