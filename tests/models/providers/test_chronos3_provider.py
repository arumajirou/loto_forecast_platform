"""T-0601 (RED): contract tests for Chronos3Provider.

Spec: specs/006-chronos3-provider/requirements.md REQ-001..REQ-008.
These tests need no GPU, no network and no weights: the isolated-environment
runner is replaced by a fake ``subprocess.run`` and the path constants of
``loto.models.providers.chronos3`` are monkeypatched to temporary files.

Implementers (T-0604, T-0605) must not edit this file.
"""

from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pandas as pd
import pytest

from loto.models.catalog import ModelSpec
from loto.models.providers.base import FoundationProviderError

MODULE_NAME = "loto.models.providers.chronos3"
MODEL_ID = "chronos-3-base"
REPO_ID = "amazon/chronos-3-base"
VALID_REVISION = "0123456789abcdef0123456789abcdef01234567"
QUANTILE_LEVELS = [0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
MEDIAN_INDEX = QUANTILE_LEVELS.index(0.5)
POSITIONS = [f"n{i}" for i in range(1, 8)]


# ---------------------------------------------------------------- fixtures


def _history(rows: int = 520, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame(
        rng.integers(1, 32, size=(rows, 7)).astype(float),
        columns=POSITIONS,
    )
    frame["draw_date"] = pd.date_range("2015-01-06", periods=rows, freq="7D").strftime("%Y-%m-%d")
    return frame


@pytest.fixture()
def history() -> pd.DataFrame:
    return _history()


@pytest.fixture()
def chronos3() -> ModuleType:
    return importlib.import_module(MODULE_NAME)


@pytest.fixture()
def fake_env(chronos3: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict:
    env_dir = tmp_path / "environments" / "chronos3-py313"
    python_path = env_dir / ".venv" / "bin" / "python"
    python_path.parent.mkdir(parents=True)
    python_path.write_text("#!/bin/sh\n", encoding="utf-8")
    runner_path = tmp_path / "scripts" / "run_chronos_3_provider.py"
    runner_path.parent.mkdir(parents=True)
    runner_path.write_text("# fake runner\n", encoding="utf-8")
    monkeypatch.setattr(chronos3, "CHRONOS_3_ENV", env_dir)
    monkeypatch.setattr(chronos3, "CHRONOS_3_PYTHON", python_path)
    monkeypatch.setattr(chronos3, "CHRONOS_3_RUNNER", runner_path)
    return {"python": python_path, "runner": runner_path}


def _quantile_rows() -> list[list[float]]:
    """Seven monotonic quantile rows; row i is centred on 10 + i."""
    offsets = np.linspace(-6.0, 6.0, len(QUANTILE_LEVELS))
    return [[float(10 + i + offset) for offset in offsets] for i in range(7)]


def _ok_response(request: dict[str, Any]) -> dict[str, Any]:
    quantiles = _quantile_rows()
    return {
        "schema_version": 1,
        "status": "OK",
        "model_id": MODEL_ID,
        "repo_id": REPO_ID,
        "revision": request["revision"],
        "snapshot_path": request.get("snapshot_path", "/fake/snapshot"),
        "predictions": [row[MEDIAN_INDEX] for row in quantiles],
        "quantiles": quantiles,
        "quantile_levels": list(QUANTILE_LEVELS),
        "device": request.get("device", "cpu"),
        "peak_vram_bytes": 0,
        "properties": {
            "weight_path": "/fake/snapshot/model.safetensors",
            "weight_sha256": "a" * 64,
            "config_sha256": "b" * 64,
        },
    }


class FakeRunner:
    """Replacement for subprocess.run that records calls and writes a response."""

    def __init__(self, respond=_ok_response, write_response: bool = True, returncode: int = 0):
        self.respond = respond
        self.write_response = write_response
        self.returncode = returncode
        self.calls: list[list[str]] = []
        self.requests: list[dict[str, Any]] = []

    def __call__(self, cmd, *args, **kwargs):
        cmd = [str(part) for part in cmd]
        self.calls.append(cmd)
        request_path = Path(cmd[cmd.index("--request") + 1])
        response_path = Path(cmd[cmd.index("--response") + 1])
        request = json.loads(request_path.read_text(encoding="utf-8"))
        self.requests.append(request)
        if self.write_response:
            response_path.write_text(json.dumps(self.respond(request)), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, self.returncode, stdout="", stderr="fake stderr")


def _spec() -> ModelSpec:
    return ModelSpec(
        MODEL_ID,
        "tsfm",
        "chronos",
        "foundation",
        "Chronos3Pipeline",
        "p0",
        "chronos",
        default_params={"model_name": REPO_ID, "revision": VALID_REVISION},
    )


def _provider(chronos3: ModuleType, revision: str = VALID_REVISION):
    return chronos3.Chronos3Provider(
        _spec(),
        {"model_name": REPO_ID, "revision": revision},
        seed=42,
        device="cpu",
        precision="float32",
    )


def _install_runner(monkeypatch: pytest.MonkeyPatch, chronos3: ModuleType, runner: FakeRunner):
    monkeypatch.setattr(chronos3.subprocess, "run", runner)


# ---------------------------------------------------------------- REQ-001


def test_registry_maps_chronos3(chronos3: ModuleType) -> None:
    from loto.models.providers.registry import FOUNDATION_PROVIDERS, get_foundation_provider

    assert FOUNDATION_PROVIDERS["chronos-3-base"] is chronos3.Chronos3Provider
    assert get_foundation_provider(_spec()) is chronos3.Chronos3Provider
    # Existing entries are unchanged (REQ-012 guard).
    assert FOUNDATION_PROVIDERS["chronos-2"].__name__ == "ChronosProvider"


# ---------------------------------------------------------------- REQ-002


@pytest.mark.parametrize(
    "revision",
    ["main", "", "0123456", "0123456789ABCDEF0123456789ABCDEF01234567", "g" * 40, "0" * 41],
)
def test_rejects_non_sha_revision(chronos3: ModuleType, fake_env: dict, revision: str) -> None:
    provider = _provider(chronos3, revision=revision)
    with pytest.raises(FoundationProviderError) as excinfo:
        provider.load()
    assert excinfo.value.status == "INVALID_REQUEST"


def test_accepts_full_sha_revision(chronos3: ModuleType, fake_env: dict) -> None:
    provider = _provider(chronos3)
    assert provider.load() is provider


# ---------------------------------------------------------------- environment checks


def test_missing_env_python_is_dependency_missing(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(chronos3, "CHRONOS_3_PYTHON", tmp_path / "absent" / "python")
    with pytest.raises(FoundationProviderError) as excinfo:
        _provider(chronos3).validate_environment()
    assert excinfo.value.status == "DEPENDENCY_MISSING"


def test_missing_runner_is_not_implemented(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(chronos3, "CHRONOS_3_RUNNER", tmp_path / "absent_runner.py")
    with pytest.raises(FoundationProviderError) as excinfo:
        _provider(chronos3).validate_environment()
    assert excinfo.value.status == "PROVIDER_NOT_IMPLEMENTED"


# ---------------------------------------------------------------- REQ-003 / REQ-004


@pytest.mark.parametrize("dropped", ["n7", "n1", "draw_date"])
def test_missing_columns_rejected(
    chronos3: ModuleType,
    fake_env: dict,
    monkeypatch: pytest.MonkeyPatch,
    history: pd.DataFrame,
    dropped: str,
) -> None:
    runner = FakeRunner()
    _install_runner(monkeypatch, chronos3, runner)
    provider = _provider(chronos3).load()
    with pytest.raises(FoundationProviderError) as excinfo:
        provider.predict(history.drop(columns=[dropped]))
    assert excinfo.value.status == "INVALID_REQUEST"
    assert runner.calls == []


def test_nan_history_rejected(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, history: pd.DataFrame
) -> None:
    runner = FakeRunner()
    _install_runner(monkeypatch, chronos3, runner)
    broken = history.copy()
    broken.loc[100, "n3"] = np.nan
    provider = _provider(chronos3).load()
    with pytest.raises(FoundationProviderError) as excinfo:
        provider.predict(broken)
    assert excinfo.value.status == "INVALID_REQUEST"
    assert runner.calls == []


# ---------------------------------------------------------------- REQ-005


def test_predict_returns_median_shape_7(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, history: pd.DataFrame
) -> None:
    runner = FakeRunner()
    _install_runner(monkeypatch, chronos3, runner)
    provider = _provider(chronos3).load()

    prediction = provider.predict(history)

    assert isinstance(prediction, np.ndarray)
    assert prediction.shape == (7,)
    assert np.issubdtype(prediction.dtype, np.floating)
    assert np.all(np.isfinite(prediction))
    expected_median = np.array([row[MEDIAN_INDEX] for row in _quantile_rows()])
    np.testing.assert_allclose(prediction, expected_median)


def test_predict_sends_pinned_request(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, history: pd.DataFrame
) -> None:
    runner = FakeRunner()
    _install_runner(monkeypatch, chronos3, runner)
    _provider(chronos3).load().predict(history)

    assert len(runner.calls) == 1
    cmd = runner.calls[0]
    assert cmd[0] == str(fake_env["python"])
    assert cmd[1] == str(fake_env["runner"])

    request = runner.requests[0]
    assert request["schema_version"] == 1
    assert request["model_id"] == MODEL_ID
    assert request["repo_id"] == REPO_ID
    assert request["revision"] == VALID_REVISION
    assert request["local_files_only"] is True
    assert request["device"] == "cpu"
    assert request["seed"] == 42
    assert request["prediction_length"] == 1
    assert request["batch_size"] == 7
    assert request["context_length"] == 2048
    assert request["quantile_levels"] == QUANTILE_LEVELS
    snapshot = request["snapshot_path"].replace("\\", "/")
    assert "models--amazon--chronos-3-base" in snapshot
    assert snapshot.endswith(f"snapshots/{VALID_REVISION}")
    assert len(request["history"]) == len(history)
    assert set(request["history"][0]) == set(POSITIONS) | {"draw_date"}


# ---------------------------------------------------------------- REQ-006


def test_quantiles_monotonic(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, history: pd.DataFrame
) -> None:
    _install_runner(monkeypatch, chronos3, FakeRunner())
    provider = _provider(chronos3).load()
    assert provider.last_quantiles is None
    assert provider.last_quantile_levels is None

    provider.predict(history)

    quantiles = provider.last_quantiles
    assert isinstance(quantiles, np.ndarray)
    assert quantiles.shape == (7, len(QUANTILE_LEVELS))
    assert np.all(np.diff(quantiles, axis=1) >= 0)
    assert provider.last_quantile_levels == QUANTILE_LEVELS


def test_non_monotonic_quantiles_are_invalid_output(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, history: pd.DataFrame
) -> None:
    def respond(request: dict[str, Any]) -> dict[str, Any]:
        response = _ok_response(request)
        response["quantiles"][2] = list(reversed(response["quantiles"][2]))
        return response

    _install_runner(monkeypatch, chronos3, FakeRunner(respond=respond))
    with pytest.raises(FoundationProviderError) as excinfo:
        _provider(chronos3).load().predict(history)
    assert excinfo.value.status == "INVALID_OUTPUT"


def test_wrong_quantile_shape_is_invalid_output(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, history: pd.DataFrame
) -> None:
    def respond(request: dict[str, Any]) -> dict[str, Any]:
        response = _ok_response(request)
        response["quantiles"] = response["quantiles"][:6]
        return response

    _install_runner(monkeypatch, chronos3, FakeRunner(respond=respond))
    with pytest.raises(FoundationProviderError) as excinfo:
        _provider(chronos3).load().predict(history)
    assert excinfo.value.status == "INVALID_OUTPUT"


# ---------------------------------------------------------------- REQ-007


def test_runner_error_propagates(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, history: pd.DataFrame
) -> None:
    def respond(request: dict[str, Any]) -> dict[str, Any]:
        return {"status": "MODEL_WEIGHTS_MISSING", "message": "snapshot not cached"}

    _install_runner(monkeypatch, chronos3, FakeRunner(respond=respond))
    with pytest.raises(FoundationProviderError) as excinfo:
        _provider(chronos3).load().predict(history)
    assert excinfo.value.status == "MODEL_WEIGHTS_MISSING"
    assert "snapshot not cached" in str(excinfo.value)


# ---------------------------------------------------------------- REQ-008


def test_missing_response_fails(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, history: pd.DataFrame
) -> None:
    _install_runner(monkeypatch, chronos3, FakeRunner(write_response=False, returncode=3))
    with pytest.raises(FoundationProviderError) as excinfo:
        _provider(chronos3).load().predict(history)
    assert excinfo.value.status == "PROVIDER_EXECUTION_FAILED"
    assert "rc=3" in str(excinfo.value)


# ---------------------------------------------------------------- properties


def test_inspect_properties_reports_pins(
    chronos3: ModuleType, fake_env: dict, monkeypatch: pytest.MonkeyPatch, history: pd.DataFrame
) -> None:
    _install_runner(monkeypatch, chronos3, FakeRunner())
    provider = _provider(chronos3).load()
    provider.predict(history)

    properties = provider.inspect_properties()
    assert properties["model_id"] == MODEL_ID
    assert properties["repo_id"] == REPO_ID
    assert properties["revision"] == VALID_REVISION
    assert properties["quantile_levels"] == QUANTILE_LEVELS
    assert properties["weight_sha256"] == "a" * 64
    assert properties["config_sha256"] == "b" * 64
