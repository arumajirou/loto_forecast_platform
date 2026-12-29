"""T-5011 (RED): the Chronos-3 runner passes every inference argument explicitly.

Issue #481 task 1: ``predict_quantiles`` must receive eight explicit keyword
arguments and the response ``properties`` must record the values really passed.
No torch, no chronos package, no GPU, no weights: the runner is loaded by file
path and driven with a fake pipeline factory.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER_PATH = ROOT / "scripts" / "run_chronos_3_provider.py"

QUANTILE_LEVELS = [0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
POSITIONS = [f"n{i}" for i in range(1, 8)]

# The eight arguments issue #481 task 1 requires predict_quantiles to receive.
EXPLICIT_ARGS: dict[str, Any] = {
    "batch_size": 7,
    "context_length": 2048,
    "cross_learning": False,
    "snap_integers": False,
    "symmetric_averaging": True,
    "trend_differencing": False,
    "context_upsampling": True,
    "clip_nonnegative": True,
}


@pytest.fixture()
def runner() -> ModuleType:
    assert RUNNER_PATH.is_file(), f"runner missing: {RUNNER_PATH}"
    spec = importlib.util.spec_from_file_location("chronos3_settings_runner", RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def snapshot(tmp_path: Path, runner: ModuleType, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "models--amazon--chronos-3-base" / "snapshots" / "rev"
    path.mkdir(parents=True)
    (path / "config.json").write_text('{"architectures": ["Chronos3Model"]}', encoding="utf-8")
    (path / "model.safetensors").write_bytes(b"fake-weights-for-unit-test")
    # T-5014 filled the real hashes; patch both to the fake files (as test_chronos3_six_games.py).
    monkeypatch.setattr(
        runner, "EXPECTED_WEIGHT_SHA256", runner._sha256(path / "model.safetensors")
    )
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", runner._sha256(path / "config.json"))
    return path


def _history(rows: int, seed: int = 7) -> list[dict[str, Any]]:
    rng = np.random.default_rng(seed)
    values = rng.integers(1, 32, size=(rows, 7))
    return [
        {**{POSITIONS[j]: int(values[i, j]) for j in range(7)}, "draw_date": f"d{i:05d}"}
        for i in range(rows)
    ]


def _request(runner: ModuleType, snapshot: Path) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "model_id": "chronos-3-base",
        "repo_id": "amazon/chronos-3-base",
        "revision": runner.REVISION,
        "snapshot_path": str(snapshot),
        "local_files_only": True,
        "device": "cpu",
        "dtype": "float32",
        "seed": 42,
        "prediction_length": 1,
        "batch_size": 7,
        "context_length": 2048,
        "quantile_levels": list(QUANTILE_LEVELS),
        "history": _history(2048),
    }


class FakePipeline:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def predict_quantiles(
        self,
        inputs: list[Any],
        prediction_length: int | None = None,
        quantile_levels: list[float] | None = None,
        **kwargs: Any,
    ) -> tuple[list[Any], list[Any]]:
        self.calls.append(
            {
                "inputs": [np.asarray(series, dtype=float) for series in inputs],
                "prediction_length": prediction_length,
                "quantile_levels": list(quantile_levels),
                "kwargs": kwargs,
            }
        )
        offsets = np.linspace(-6.0, 6.0, len(quantile_levels))
        quantiles = [
            (np.float64(10 + i) + offsets).reshape(1, 1, len(quantile_levels)) for i in range(7)
        ]
        means = [np.array([[100.0 + i]]) for i in range(7)]
        return quantiles, means


class FakeFactory:
    def __init__(self) -> None:
        self.pipeline = FakePipeline()

    def __call__(self, snapshot_path: str, device: str) -> FakePipeline:
        return self.pipeline


def test_predict_quantiles_receives_exactly_the_eight_arguments(
    runner: ModuleType, snapshot: Path
) -> None:
    factory = FakeFactory()
    response = runner.run_provider(_request(runner, snapshot), factory)
    assert response["status"] == "OK", response
    assert len(factory.pipeline.calls) == 1
    assert factory.pipeline.calls[0]["kwargs"] == EXPLICIT_ARGS


def test_cross_learning_and_snap_integers_are_disabled(runner: ModuleType, snapshot: Path) -> None:
    factory = FakeFactory()
    response = runner.run_provider(_request(runner, snapshot), factory)
    assert response["status"] == "OK", response
    kwargs = factory.pipeline.calls[0]["kwargs"]
    assert kwargs.get("cross_learning") is False
    assert kwargs.get("snap_integers") is False


def test_response_properties_record_the_passed_values(runner: ModuleType, snapshot: Path) -> None:
    response = runner.run_provider(_request(runner, snapshot), FakeFactory())
    assert response["status"] == "OK", response
    properties = response["properties"]
    assert properties.get("batch_size") == 7
    assert properties.get("context_length") == 2048
    assert properties.get("cross_learning") is False
    assert properties.get("snap_integers") is False
    assert properties.get("symmetric_averaging") is True
    assert properties.get("trend_differencing") is False
    assert properties.get("context_upsampling") is True
    assert properties.get("clip_nonnegative") is True
