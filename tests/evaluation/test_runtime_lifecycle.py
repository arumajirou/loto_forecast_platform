from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_lifecycle import (
    RuntimeCapability,
    RuntimeIdentity,
    execute_series,
)
from loto.evaluation.runtime_manifest import RuntimeManifest


def manifest(**changes) -> RuntimeManifest:
    values = dict(
        game="mini",
        series_id="n1",
        model_id="fixture",
        model_revision="a" * 40,
        dataset=IdentityRef(identity="fixture", sha256="b" * 64),
        protocol_hash="c" * 64,
        feature_hash="d" * 64,
        environment_hash="e" * 64,
        parameter_hash="f" * 64,
        git_commit="1" * 40,
        mode="univariate",
        fold_id="fold-1",
        seed=42,
        train_start=0,
        train_end=3,
        test_start=3,
        horizon=2,
        development_rows=5,
        device="cpu",
        cpu_count=1,
        gpu_count=0,
        wall_time_seconds=60,
    )
    return RuntimeManifest.model_validate(values | changes)


class FixtureRuntime:
    def __init__(self, case="ok"):
        self.case = case
        self.calls = []

    def describe(self):
        self.calls.append("describe")
        return RuntimeCapability(
            "fixture",
            "a" * 40,
            ("mini",),
            ("univariate",),
            ("cpu",),
            2,
        )

    def load(self, request):
        self.calls.append("load")
        if self.case == "load":
            raise RuntimeError("load failed")
        identity = RuntimeIdentity(
            request.model_revision,
            request.device,
            request.environment_hash,
            request.parameter_hash,
        )
        return replace(identity, device="cuda:0") if self.case == "identity" else identity

    def fit(self, history):
        self.calls.append("fit")
        if self.case == "fit":
            raise RuntimeError("fit failed")
        history[:] = 0

    def predict(self, horizon):
        self.calls.append("predict")
        if self.case == "predict":
            raise RuntimeError("predict failed")
        if self.case == "shape":
            return np.ones((horizon, 1))
        if self.case == "nan":
            return np.full(horizon, np.nan)
        if self.case == "bool":
            return np.ones(horizon, dtype=bool)
        return np.full(horizon, 2.0)

    def unload(self):
        self.calls.append("unload")
        if self.case == "unload":
            raise RuntimeError("unload failed")


def test_success_copies_input_and_unloads():
    adapter = FixtureRuntime()
    history = np.array([1.0, 2.0, 3.0])
    result = execute_series(manifest(), adapter, history)
    assert result.values == (2.0, 2.0)
    assert result.stages[-1] == "UNLOADED"
    assert adapter.calls == ["describe", "load", "fit", "predict", "unload"]
    np.testing.assert_array_equal(history, [1.0, 2.0, 3.0])


@pytest.mark.parametrize(
    "case", ["load", "identity", "fit", "predict", "shape", "nan", "bool", "unload"]
)
def test_failure_never_returns_success_and_unloads(case):
    adapter = FixtureRuntime(case)
    with pytest.raises((RuntimeError, ValueError)):
        execute_series(manifest(), adapter, np.ones(3))
    assert adapter.calls[-1] == "unload"


@pytest.mark.parametrize(
    "changes",
    [
        {"game": "loto6"},
        {"mode": "univariate_exogenous"},
        {"model_revision": "b" * 40},
        {"device": "cuda:0", "gpu_count": 1},
    ],
)
def test_unsupported_rejected_before_load(changes):
    adapter = FixtureRuntime()
    with pytest.raises(ValueError):
        execute_series(manifest(**changes), adapter, np.ones(3))
    assert adapter.calls == ["describe"]


@pytest.mark.parametrize("history", [np.ones(2), np.ones(3, dtype=bool), np.full(3, np.inf)])
def test_invalid_history_rejected_before_load(history):
    adapter = FixtureRuntime()
    with pytest.raises(ValueError):
        execute_series(manifest(), adapter, history)
    assert adapter.calls == ["describe"]
