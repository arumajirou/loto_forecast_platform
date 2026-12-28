"""T-5014 (RED): pinned Chronos-3 weight hashes stop a mismatch before load.

Issue #481 task 3: the hashes recorded by T-0606 are fixed values in the
runner; a mismatch returns MODEL_WEIGHTS_MISSING before the pipeline factory
runs, and no production path skips the comparison. No torch, no chronos
package, no GPU, no weights: the runner is loaded by file path and driven with
a fake pipeline factory and synthetic history.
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
ROWS = 30
# Fake payload bytes; they never match the hashes pinned from T-0606.
WEIGHT_BYTES = b"fake-weights-for-unit-test"
CONFIG_BYTES = b'{"architectures": ["Chronos3Model"]}'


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
    (path / "config.json").write_bytes(CONFIG_BYTES)
    (path / "model.safetensors").write_bytes(WEIGHT_BYTES)
    return path


def _history() -> list[dict[str, Any]]:
    rng = np.random.default_rng(7)
    values = rng.integers(0, 32, size=(ROWS, 7))
    return [
        {
            **{f"n{j + 1}": int(values[i, j]) for j in range(7)},
            "draw_date": f"d{i:05d}",
        }
        for i in range(ROWS)
    ]


def _request(runner: ModuleType, snapshot: Path, **overrides: Any) -> dict[str, Any]:
    request: dict[str, Any] = {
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
    request.update(overrides)
    return request


class FakePipeline:
    """Returns seven quantile items shaped like the real pipeline."""

    def predict_quantiles(
        self,
        inputs: Any,
        prediction_length: int | None = None,
        quantile_levels: list[float] | None = None,
        **kwargs: Any,
    ) -> tuple[list[Any], list[Any]]:
        levels = list(quantile_levels or [])
        offsets = np.linspace(-6.0, 6.0, len(levels))
        quantiles = [(np.float64(10.0 + i) + offsets).reshape(1, 1, len(levels)) for i in range(7)]
        means = [np.array([[100.0 + i]]) for i in range(7)]
        return quantiles, means


class FakeFactory:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(self, snapshot_path: str, device: str) -> FakePipeline:
        self.calls.append((snapshot_path, device))
        return FakePipeline()


# ---------------------------------------------------------------- case 1


def test_one_changed_byte_gives_weights_missing(runner: ModuleType, snapshot: Path) -> None:
    # The fake payload differs from the pinned T-0606 weights at every byte;
    # the runner must stop before the factory loads the model.
    factory = FakeFactory()

    response = runner.run_provider(_request(runner, snapshot), factory)

    assert response["status"] == "MODEL_WEIGHTS_MISSING"
    assert factory.calls == []


# ---------------------------------------------------------------- case 2


def test_pinned_hashes_are_full_sha256_hex(runner: ModuleType) -> None:
    for value in (runner.EXPECTED_WEIGHT_SHA256, runner.EXPECTED_CONFIG_SHA256):
        assert len(value) == 64
        assert value == value.lower()
        assert all(character in "0123456789abcdef" for character in value)


def test_empty_pins_do_not_skip_the_check(
    runner: ModuleType, snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No production path skips the comparison: even empty pins must still
    # mismatch and stop before the factory is called.
    monkeypatch.setattr(runner, "EXPECTED_WEIGHT_SHA256", "")
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", "")
    factory = FakeFactory()

    response = runner.run_provider(_request(runner, snapshot), factory)

    assert response["status"] == "MODEL_WEIGHTS_MISSING"
    assert factory.calls == []
