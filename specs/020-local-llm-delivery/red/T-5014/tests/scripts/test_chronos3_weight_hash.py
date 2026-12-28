"""T-5014 (RED, issue #481 task 3): the runner pins the T-0606 weight/config
hashes; a mismatch stops with MODEL_WEIGHTS_MISSING before the factory runs,
and no production option skips the check."""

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


@pytest.fixture()
def runner() -> ModuleType:
    assert RUNNER_PATH.is_file(), f"runner missing: {RUNNER_PATH}"
    spec = importlib.util.spec_from_file_location(
        "run_chronos_3_provider_weight_hash_under_test", RUNNER_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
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


def _history() -> list[dict[str, Any]]:
    rng = np.random.default_rng(7)
    values = rng.integers(0, 32, size=(60, 7))
    return [
        {
            **{f"n{j + 1}": int(values[i, j]) for j in range(7)},
            "draw_date": f"d{i:05d}",
        }
        for i in range(60)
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
        "seed": 42,
        "prediction_length": 1,
        "batch_size": 7,
        "context_length": 2048,
        "quantile_levels": list(QUANTILE_LEVELS),
        "history": _history(),
    }


class FakePipeline:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def predict_quantiles(
        self,
        inputs: Any,
        prediction_length: int | None = None,
        quantile_levels: list[float] | None = None,
        **kwargs: Any,
    ) -> tuple[list[Any], list[Any]]:
        levels = list(quantile_levels or [])
        self.calls.append({"inputs": list(inputs), "kwargs": kwargs})
        offsets = np.linspace(-6.0, 6.0, len(levels))
        quantiles = [(np.float64(10.0 + i) + offsets).reshape(1, 1, len(levels)) for i in range(7)]
        means = [np.array([[100.0 + i]]) for i in range(7)]
        return quantiles, means


class FakeFactory:
    def __init__(self) -> None:
        self.pipeline = FakePipeline()
        self.calls: list[tuple[str, str]] = []

    def __call__(self, snapshot_path: str, device: str) -> FakePipeline:
        self.calls.append((snapshot_path, device))
        return self.pipeline


# ---------------------------------------------------------------- case 1


def test_changed_byte_gives_weights_missing(runner: ModuleType, snapshot: Path) -> None:
    # The fake snapshot bytes cannot match the pinned T-0606 hashes, so the
    # check must stop the run before the factory is called.
    factory = FakeFactory()
    response = runner.run_provider(_request(runner, snapshot), factory)
    assert response["status"] == "MODEL_WEIGHTS_MISSING", response
    assert "SHA-256 mismatch" in response["message"]
    assert factory.calls == []


# ---------------------------------------------------------------- case 2


def test_cli_defines_no_skip_option(runner: ModuleType, tmp_path: Path) -> None:
    # The CLI defines only --request and --response; any skip flag is rejected.
    request_path = tmp_path / "request.json"
    response_path = tmp_path / "response.json"
    request_path.write_text("{}", encoding="utf-8")
    base = ["--request", str(request_path), "--response", str(response_path)]
    with pytest.raises(SystemExit) as exc_info:
        runner.main([*base, "--skip-weights-check"])
    assert exc_info.value.code == 2
    with pytest.raises(SystemExit) as exc_info:
        runner.main([*base, "--no-verify"])
    assert exc_info.value.code == 2


def test_request_cannot_skip_the_check(
    runner: ModuleType, snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Unknown request fields are not options: a mismatched snapshot still stops.
    monkeypatch.setattr(runner, "EXPECTED_WEIGHT_SHA256", "a" * 64)
    request = _request(runner, snapshot)
    request["skip_hash_check"] = True
    request["expected_weight_sha256"] = ""
    factory = FakeFactory()
    response = runner.run_provider(request, factory)
    assert response["status"] == "MODEL_WEIGHTS_MISSING", response
    assert factory.calls == []
