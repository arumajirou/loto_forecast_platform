from __future__ import annotations

import numpy as np
import pytest

from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_cpu_adapter import RidgeLagRuntime
from loto.evaluation.runtime_lifecycle import execute_series
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.game.geometry import geometry_for, known_games


def request(adapter: RidgeLagRuntime, game: str = "mini", **changes) -> RuntimeManifest:
    geometry = geometry_for(game)
    return RuntimeManifest.model_validate(
        dict(
            game=game,
            series_id=geometry.column_names()[0],
            model_id="ridge-position",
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
            train_end=10,
            test_start=10,
            horizon=1,
            development_rows=12,
            device="cpu",
            cpu_count=1,
            gpu_count=0,
            wall_time_seconds=60,
        )
        | changes
    )


@pytest.mark.parametrize("game", known_games())
def test_ridge_factory_route(game, monkeypatch):
    pytest.importorskip("sklearn")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    adapter = RidgeLagRuntime("a" * 40)
    prediction = execute_series(request(adapter, game), adapter, np.arange(10, dtype=float))
    assert len(prediction.values) == 1
    assert np.isfinite(prediction.values).all()
    assert prediction.stages[-1] == "UNLOADED"
    assert adapter._runtime is None


@pytest.mark.parametrize("case", ["gap", "short", "gpu_visible", "parameter_hash"])
def test_ridge_refuses_unsupported_conditions(case, monkeypatch):
    pytest.importorskip("sklearn")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0" if case == "gpu_visible" else "")
    adapter = RidgeLagRuntime("a" * 40, lag=10 if case == "short" else 3)
    changes = {"test_start": 11} if case == "gap" else {}
    if case == "parameter_hash":
        changes["parameter_hash"] = "0" * 64
    with pytest.raises(ValueError):
        execute_series(request(adapter, **changes), adapter, np.arange(10, dtype=float))
    assert adapter._runtime is None
