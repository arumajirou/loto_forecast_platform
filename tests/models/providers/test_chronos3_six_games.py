"""T-5013 (RED): Chronos-3 provider passes the game name to the runner."""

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

from loto.game.geometry import geometry_for
from loto.models.catalog import ModelSpec

MODULE_NAME = "loto.models.providers.chronos3"
MODEL_ID = "chronos-3-base"
REPO_ID = "amazon/chronos-3-base"
VALID_REVISION = "0123456789abcdef0123456789abcdef01234567"
QUANTILE_LEVELS = [
    0.01,
    0.05,
    0.1,
    0.2,
    0.3,
    0.4,
    0.5,
    0.6,
    0.7,
    0.8,
    0.9,
    0.95,
    0.99,
]
MEDIAN_INDEX = QUANTILE_LEVELS.index(0.5)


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


@pytest.fixture()
def chronos3() -> ModuleType:
    return importlib.import_module(MODULE_NAME)


@pytest.fixture()
def fake_env(
    chronos3: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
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


class FakeRunner:
    """Records calls and writes a game-shaped response."""

    def __init__(self) -> None:
        self.seen: list[dict[str, Any]] = []

    def __call__(self, cmd: list, *args: Any, **kwargs: Any) -> subprocess.CompletedProcess:
        cmd = [str(part) for part in cmd]
        request_path = Path(cmd[cmd.index("--request") + 1])
        response_path = Path(cmd[cmd.index("--response") + 1])
        request = json.loads(request_path.read_text(encoding="utf-8"))
        self.seen.append(request)
        game = request.get("game", "loto7")
        n = geometry_for(game).positions
        offsets = np.linspace(-6.0, 6.0, len(QUANTILE_LEVELS))
        quantiles = [[float(10 + i + off) for off in offsets] for i in range(n)]
        response = {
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
        response_path.write_text(json.dumps(response), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


def _history(game: str, rows: int = 100, seed: int = 7) -> pd.DataFrame:
    geom = geometry_for(game)
    cols = geom.column_names()
    rng = np.random.default_rng(seed)
    lo, hi = geom.value_min, geom.value_max + 1
    frame = pd.DataFrame(
        rng.integers(lo, hi, size=(rows, len(cols))).astype(float),
        columns=cols,
    )
    frame["draw_date"] = pd.date_range("2015-01-06", periods=rows, freq="7D").strftime("%Y-%m-%d")
    return frame


def _provider(chronos3: ModuleType, game: str | None = None):
    params: dict[str, Any] = {
        "model_name": REPO_ID,
        "revision": VALID_REVISION,
    }
    if game is not None:
        params["game"] = game
    return chronos3.Chronos3Provider(_spec(), params, seed=42, device="cpu", precision="float32")


def _install(
    monkeypatch: pytest.MonkeyPatch,
    chronos3: ModuleType,
    runner: FakeRunner,
) -> None:
    monkeypatch.setattr(chronos3.subprocess, "run", runner)


# ---------------------------------------------------------------- case 1


def test_request_contains_game_loto7(
    chronos3: ModuleType,
    fake_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The request JSON sent to the runner includes the game field."""
    runner = FakeRunner()
    _install(monkeypatch, chronos3, runner)
    provider = _provider(chronos3, game="loto7").load()
    prediction = provider.predict(_history("loto7"))
    assert len(runner.seen) == 1
    assert runner.seen[0]["game"] == "loto7"
    assert prediction.shape == (7,)


# ---------------------------------------------------------------- case 2


def test_default_game_is_loto7(
    chronos3: ModuleType,
    fake_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without an explicit game the provider keeps the loto7 contract."""
    runner = FakeRunner()
    _install(monkeypatch, chronos3, runner)
    provider = _provider(chronos3).load()
    prediction = provider.predict(_history("loto7"))
    assert prediction.shape == (7,)
    assert runner.seen[0].get("game", "loto7") == "loto7"
