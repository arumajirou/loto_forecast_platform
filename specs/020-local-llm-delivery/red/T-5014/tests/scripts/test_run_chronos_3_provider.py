"""T-0601 (RED): contract tests for scripts/run_chronos_3_provider.py.

Spec: specs/006-chronos3-provider/requirements.md REQ-009..REQ-011.
The runner is loaded by file path and driven with a fake ``pipeline_factory``,
so these tests need no torch, no chronos package, no GPU and no weights.

The fake pipeline mimics the Chronos ``predict_quantiles`` contract used by
scripts/run_chronos_2_provider.py: it returns ``(quantiles, means)`` as two
lists of length 7; item i of ``quantiles`` reshapes to (len(QUANTILE_LEVELS),)
and item i of ``means`` to a scalar. Items are numpy arrays here and torch
tensors at runtime, so the runner must accept both.

Implementer (T-0603) must not edit this file.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER_PATH = ROOT / "scripts" / "run_chronos_3_provider.py"

MODEL_ID = "chronos-3-base"
REPO_ID = "amazon/chronos-3-base"
QUANTILE_LEVELS = [0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
MEDIAN_INDEX = QUANTILE_LEVELS.index(0.5)
POSITIONS = [f"n{i}" for i in range(1, 8)]


# ---------------------------------------------------------------- fixtures


@pytest.fixture()
def runner() -> ModuleType:
    assert RUNNER_PATH.is_file(), f"runner missing: {RUNNER_PATH}"
    spec = importlib.util.spec_from_file_location("run_chronos_3_provider_under_test", RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered so dataclasses and pickling inside the module work.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def snapshot(tmp_path: Path) -> Path:
    path = tmp_path / "models--amazon--chronos-3-base" / "snapshots" / "rev"
    path.mkdir(parents=True)
    (path / "config.json").write_text('{"architectures": ["Chronos3Model"]}', encoding="utf-8")
    (path / "model.safetensors").write_bytes(b"fake-weights-for-unit-test")
    return path


def _history(rows: int, seed: int = 7) -> list[dict[str, Any]]:
    rng = np.random.default_rng(seed)
    values = rng.integers(1, 32, size=(rows, 7))
    return [
        {**{POSITIONS[j]: int(values[i, j]) for j in range(7)}, "draw_date": f"d{i:05d}"}
        for i in range(rows)
    ]


def _request(runner: ModuleType, snapshot: Path, **overrides: Any) -> dict[str, Any]:
    request: dict[str, Any] = {
        "schema_version": 1,
        "model_id": MODEL_ID,
        "repo_id": REPO_ID,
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
        "history": _history(520),
    }
    request.update(overrides)
    return request


class FakePipeline:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def predict_quantiles(self, inputs, prediction_length=None, quantile_levels=None, **kwargs):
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
        # Means deliberately differ from medians: predictions must be the 0.5 quantile.
        means = [np.array([[100.0 + i]]) for i in range(7)]
        return quantiles, means


class FakeFactory:
    def __init__(self) -> None:
        self.pipeline = FakePipeline()
        self.calls: list[tuple[str, str]] = []

    def __call__(self, snapshot_path: str, device: str) -> FakePipeline:
        self.calls.append((snapshot_path, device))
        return self.pipeline


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- constants


def test_runner_constants(runner: ModuleType) -> None:
    assert runner.MODEL_ID == MODEL_ID
    assert runner.REPO_ID == REPO_ID
    assert isinstance(runner.REVISION, str) and len(runner.REVISION) == 40
    assert all(ch in "0123456789abcdef" for ch in runner.REVISION)
    assert runner.QUANTILE_LEVELS == QUANTILE_LEVELS
    assert runner.FIXED_SEED == 42
    assert runner.FIXED_PREDICTION_LENGTH == 1
    assert runner.FIXED_CONTEXT_LENGTH == 2048
    assert runner.FIXED_BATCH_SIZE == 7


def test_runner_does_not_import_torch_at_module_level() -> None:
    source = RUNNER_PATH.read_text(encoding="utf-8")
    top_level = [line for line in source.splitlines() if not line.startswith((" ", "\t"))]
    assert not any(line.startswith(("import torch", "from torch")) for line in top_level)
    assert not any(line.startswith(("import chronos", "from chronos")) for line in top_level)


# ---------------------------------------------------------------- REQ-009


@pytest.mark.parametrize(
    "field,value",
    [
        ("model_id", "chronos-2"),
        ("repo_id", "amazon/chronos-2"),
        ("revision", "f" * 40),
        ("local_files_only", False),
    ],
)
def test_runner_rejects_unsupported_request(
    runner: ModuleType, snapshot: Path, field: str, value: Any
) -> None:
    factory = FakeFactory()
    response = runner.run_provider(_request(runner, snapshot, **{field: value}), factory)
    assert response["status"] != "OK"
    assert response["message"]
    assert factory.calls == []


@pytest.mark.parametrize(
    "field,value",
    [("seed", 7), ("prediction_length", 2), ("context_length", 512), ("batch_size", 8)],
)
def test_runner_rejects_non_fixed_parameters(
    runner: ModuleType, snapshot: Path, field: str, value: Any
) -> None:
    factory = FakeFactory()
    response = runner.run_provider(_request(runner, snapshot, **{field: value}), factory)
    assert response["status"] == "INVALID_REQUEST"
    assert factory.calls == []


def test_runner_rejects_missing_snapshot_files(runner: ModuleType, snapshot: Path) -> None:
    (snapshot / "model.safetensors").unlink()
    factory = FakeFactory()
    response = runner.run_provider(_request(runner, snapshot), factory)
    assert response["status"] == "MODEL_WEIGHTS_MISSING"
    assert factory.calls == []


def test_runner_rejects_pinned_hash_mismatch(
    runner: ModuleType, snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", "f" * 64)
    factory = FakeFactory()
    response = runner.run_provider(_request(runner, snapshot), factory)
    assert response["status"] == "MODEL_WEIGHTS_MISSING"
    assert factory.calls == []


def test_main_writes_error_response_and_exits_zero(
    runner: ModuleType, snapshot: Path, tmp_path: Path
) -> None:
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    request_path.write_text(
        json.dumps(_request(runner, snapshot, model_id="not-a-model")), encoding="utf-8"
    )

    exit_code = runner.main(["--request", str(request_path), "--response", str(response_path)])

    assert exit_code == 0
    response = json.loads(response_path.read_text(encoding="utf-8"))
    assert response["status"] != "OK"
    assert response["message"]


# ---------------------------------------------------------------- REQ-010


def test_runner_uses_fixed_parameters(
    runner: ModuleType, snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        runner, "EXPECTED_WEIGHT_SHA256", runner._sha256(snapshot / "model.safetensors")
    )
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", runner._sha256(snapshot / "config.json"))
    factory = FakeFactory()
    request = _request(runner, snapshot, history=_history(2100))

    response = runner.run_provider(request, factory)

    assert response["status"] == "OK", response
    assert factory.calls == [(str(snapshot), "cpu")]
    assert len(factory.pipeline.calls) == 1
    call = factory.pipeline.calls[0]
    assert call["prediction_length"] == 1
    assert call["quantile_levels"] == QUANTILE_LEVELS
    assert len(call["inputs"]) == 7
    for position, series in enumerate(call["inputs"], start=1):
        expected = [float(row[f"n{position}"]) for row in request["history"][-2048:]]
        assert series.shape == (2048,)
        np.testing.assert_allclose(series, expected)


def test_runner_predictions_are_medians(
    runner: ModuleType, snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        runner, "EXPECTED_WEIGHT_SHA256", runner._sha256(snapshot / "model.safetensors")
    )
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", runner._sha256(snapshot / "config.json"))
    response = runner.run_provider(_request(runner, snapshot), FakeFactory())

    assert response["status"] == "OK", response
    quantiles = np.asarray(response["quantiles"], dtype=float)
    assert quantiles.shape == (7, len(QUANTILE_LEVELS))
    assert np.all(np.diff(quantiles, axis=1) >= 0)
    assert response["quantile_levels"] == QUANTILE_LEVELS
    np.testing.assert_allclose(response["predictions"], quantiles[:, MEDIAN_INDEX])
    assert np.all(np.isfinite(response["predictions"]))


# ---------------------------------------------------------------- REQ-011


def test_runner_response_fields(
    runner: ModuleType, snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        runner, "EXPECTED_WEIGHT_SHA256", runner._sha256(snapshot / "model.safetensors")
    )
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", runner._sha256(snapshot / "config.json"))
    response = runner.run_provider(_request(runner, snapshot), FakeFactory())

    assert response["status"] == "OK", response
    assert response["model_id"] == MODEL_ID
    assert response["repo_id"] == REPO_ID
    assert response["revision"] == runner.REVISION
    assert Path(response["snapshot_path"]) == snapshot.resolve()
    assert response["device"] == "cpu"
    assert response["peak_vram_bytes"] == 0
    properties = response["properties"]
    assert Path(properties["weight_path"]).name == "model.safetensors"
    assert properties["weight_sha256"] == _sha256(snapshot / "model.safetensors")
    assert properties["config_sha256"] == _sha256(snapshot / "config.json")
    json.dumps(response)  # response must be JSON-serialisable


def test_main_writes_ok_response(
    runner: ModuleType, snapshot: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        runner, "EXPECTED_WEIGHT_SHA256", runner._sha256(snapshot / "model.safetensors")
    )
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", runner._sha256(snapshot / "config.json"))
    factory = FakeFactory()
    monkeypatch.setattr(runner, "default_pipeline_factory", factory)
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    request_path.write_text(json.dumps(_request(runner, snapshot)), encoding="utf-8")

    exit_code = runner.main(["--request", str(request_path), "--response", str(response_path)])

    assert exit_code == 0
    response = json.loads(response_path.read_text(encoding="utf-8"))
    assert response["status"] == "OK", response
    assert len(factory.calls) == 1
