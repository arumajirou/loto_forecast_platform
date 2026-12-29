"""T-5012 (RED): six-game support in scripts/run_chronos_3_provider.py.

Issue #481 task 2: position count and column names come from
``geometry_for(game).column_names()``; omitting ``game`` keeps the seven-column
(loto7) contract. No torch, no chronos package, no GPU, no weights: the runner
is loaded by file path and driven with a fake pipeline factory.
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

# (game, positions, column prefix), from loto.game.geometry.GEOMETRIES.
SIX_GAMES: list[tuple[str, int, str]] = [
    ("mini", 5, "n"),
    ("loto6", 6, "n"),
    ("loto7", 7, "n"),
    ("bingo5", 8, "n"),
    ("numbers3", 3, "d"),
    ("numbers4", 4, "d"),
]
ROWS = 60


@pytest.fixture()
def runner() -> ModuleType:
    assert RUNNER_PATH.is_file(), f"runner missing: {RUNNER_PATH}"
    spec = importlib.util.spec_from_file_location(
        "run_chronos_3_provider_six_games_under_test", RUNNER_PATH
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


def _history(positions: int, prefix: str, seed: int = 7) -> list[dict[str, Any]]:
    rng = np.random.default_rng(seed)
    values = rng.integers(0, 32, size=(ROWS, positions))
    return [
        {
            **{f"{prefix}{j + 1}": int(values[i, j]) for j in range(positions)},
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
        "history": _history(7, "n"),
    }
    request.update(overrides)
    return request


class FakePipeline:
    """Returns ``positions`` quantile items shaped like the real pipeline."""

    def __init__(self, positions: int) -> None:
        self.positions = positions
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
        quantiles = [
            (np.float64(10.0 + i) + offsets).reshape(1, 1, len(levels))
            for i in range(self.positions)
        ]
        means = [np.array([[100.0 + i]]) for i in range(self.positions)]
        return quantiles, means


class FakeFactory:
    def __init__(self, positions: int) -> None:
        self.pipeline = FakePipeline(positions)
        self.calls: list[tuple[str, str]] = []

    def __call__(self, snapshot_path: str, device: str) -> FakePipeline:
        self.calls.append((snapshot_path, device))
        return self.pipeline


# ---------------------------------------------------------------- case 1


@pytest.mark.parametrize("game,positions,prefix", SIX_GAMES)
def test_six_game_output_shapes(
    runner: ModuleType,
    snapshot: Path,
    game: str,
    positions: int,
    prefix: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        runner, "EXPECTED_WEIGHT_SHA256", runner._sha256(snapshot / "model.safetensors")
    )
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", runner._sha256(snapshot / "config.json"))
    factory = FakeFactory(positions)
    request = _request(runner, snapshot, game=game, history=_history(positions, prefix))

    response = runner.run_provider(request, factory)

    assert response["status"] == "OK", response
    predictions = np.asarray(response["predictions"], dtype=float)
    quantiles = np.asarray(response["quantiles"], dtype=float)
    assert predictions.shape == (positions,)
    assert quantiles.shape == (positions, len(QUANTILE_LEVELS))
    assert len(factory.calls) == 1
    inputs = factory.pipeline.calls[0]["inputs"]
    assert len(inputs) == positions
    assert all(len(series) == ROWS for series in inputs)


# ---------------------------------------------------------------- case 2


def test_extra_position_is_rejected(
    runner: ModuleType, snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # loto6 has six positions (n1..n6); an n7 column is an extra position.
    monkeypatch.setattr(
        runner, "EXPECTED_WEIGHT_SHA256", runner._sha256(snapshot / "model.safetensors")
    )
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", runner._sha256(snapshot / "config.json"))
    factory = FakeFactory(7)
    request = _request(runner, snapshot, game="loto6", history=_history(7, "n"))

    response = runner.run_provider(request, factory)

    assert response["status"] == "INVALID_REQUEST"
    assert factory.calls == []


def test_missing_position_is_not_padded(
    runner: ModuleType, snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # bingo5 has eight positions; a history that stops at n7 must not be padded.
    monkeypatch.setattr(
        runner, "EXPECTED_WEIGHT_SHA256", runner._sha256(snapshot / "model.safetensors")
    )
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", runner._sha256(snapshot / "config.json"))
    factory = FakeFactory(7)
    request = _request(runner, snapshot, game="bingo5", history=_history(7, "n"))

    response = runner.run_provider(request, factory)

    assert response["status"] == "INVALID_REQUEST"
    assert factory.calls == []


# ---------------------------------------------------------------- case 3


def test_omitting_game_keeps_seven_column_contract(
    runner: ModuleType, snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        runner, "EXPECTED_WEIGHT_SHA256", runner._sha256(snapshot / "model.safetensors")
    )
    monkeypatch.setattr(runner, "EXPECTED_CONFIG_SHA256", runner._sha256(snapshot / "config.json"))
    factory = FakeFactory(7)

    response = runner.run_provider(_request(runner, snapshot), factory)

    assert response["status"] == "OK", response
    predictions = np.asarray(response["predictions"], dtype=float)
    quantiles = np.asarray(response["quantiles"], dtype=float)
    assert predictions.shape == (7,)
    assert quantiles.shape == (7, len(QUANTILE_LEVELS))
    assert len(factory.pipeline.calls[0]["inputs"]) == 7
