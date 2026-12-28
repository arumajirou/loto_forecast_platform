"""T-5014 (RED): the pinned Chronos-3 weight hashes block a mismatched snapshot.

Issue #481 task 3: the sha256 values recorded by T-0606 must be filled into
scripts/run_chronos_3_provider.py; a mismatched snapshot stops the request with
MODEL_WEIGHTS_MISSING before the pipeline factory is called, and both constants
are pinned so no production option can skip the check. No torch, no GPU, no
real weights, no network.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER_PATH = ROOT / "scripts" / "run_chronos_3_provider.py"

# The two hashes T-0606 recorded in specs/006-chronos3-provider/tasks.yaml.
PINNED_WEIGHT_SHA256 = "ff8ec0605f8fa6114fa8b9a379a016babb547c7dada91c007ac9bea7643a8ccc"
PINNED_CONFIG_SHA256 = "1ddbfda3e4cdd21e7c00868d15e23a2d4ae7ec2c6afef832cd487518b246322b"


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


def _history() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index in range(2):
        row: dict[str, Any] = {f"n{position}": index + position for position in range(1, 8)}
        row["draw_date"] = f"d{index:05d}"
        rows.append(row)
    return rows


class FakePipeline:
    def predict_quantiles(self, **kwargs: Any) -> tuple[list[Any], list[Any]]:
        levels = list(kwargs["quantile_levels"])
        quantiles = [[0.0] * len(levels) for _ in range(7)]
        means = [[0.0] for _ in range(7)]
        return quantiles, means


class FakeFactory:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(self, snapshot_path: str, device: str) -> FakePipeline:
        self.calls.append((snapshot_path, device))
        return FakePipeline()


# ---------------------------------------------------------------- case 1


def test_mismatched_weight_stops_before_the_factory(runner: ModuleType, tmp_path: Path) -> None:
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "config.json").write_text('{"architectures": ["Chronos3Model"]}', encoding="utf-8")
    (snapshot / "model.safetensors").write_bytes(b"fake-weights-for-unit-test")
    factory = FakeFactory()

    response = runner.run_provider({"snapshot_path": str(snapshot), "history": _history()}, factory)

    assert response["status"] == "MODEL_WEIGHTS_MISSING", response
    assert "SHA-256 mismatch" in response["message"]
    assert factory.calls == []


# ---------------------------------------------------------------- case 2


def test_expected_hashes_are_pinned_to_t0606_values(runner: ModuleType) -> None:
    assert runner.EXPECTED_WEIGHT_SHA256 == PINNED_WEIGHT_SHA256
    assert runner.EXPECTED_CONFIG_SHA256 == PINNED_CONFIG_SHA256
