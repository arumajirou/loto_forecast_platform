from __future__ import annotations

import pytest
from pydantic import ValidationError

from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.game.geometry import known_games


def payload() -> dict:
    return {
        "game": "mini",
        "series_id": "n1",
        "model_id": "fixture",
        "model_revision": "a" * 40,
        "dataset": {"identity": "development", "sha256": "b" * 64},
        "protocol_hash": "c" * 64,
        "feature_hash": "d" * 64,
        "environment_hash": "e" * 64,
        "parameter_hash": "f" * 64,
        "git_commit": "1" * 40,
        "mode": "univariate",
        "fold_id": "fold-1",
        "seed": 42,
        "train_start": 0,
        "train_end": 100,
        "test_start": 100,
        "horizon": 10,
        "development_rows": 110,
        "device": "cpu",
        "cpu_count": 8,
        "gpu_count": 0,
        "wall_time_seconds": 600,
    }


@pytest.mark.parametrize("game", known_games())
def test_supported_games(game: str) -> None:
    value = RuntimeManifest.model_validate(payload() | {"game": game})
    assert value.game == game


def test_run_identity_separate_from_execution_identity() -> None:
    first = RuntimeManifest.model_validate(payload())
    second = RuntimeManifest.model_validate(payload())
    assert first.run_id != second.run_id
    assert first.manifest_hash != second.manifest_hash
    assert first.execution_hash == second.execution_hash


@pytest.mark.parametrize(
    "changes",
    [
        {"game": "unknown"},
        {"model_revision": "main"},
        {"protocol_hash": "invalid"},
        {"mode": "multivariate"},
        {"train_start": 100},
        {"test_start": 99},
        {"horizon": 11},
        {"cpu_count": 9},
        {"gpu_count": 1},
        {"device": "cuda"},
        {"wall_time_seconds": 7201},
        {"seed": True},
    ],
)
def test_invalid_execution_rejected(changes: dict) -> None:
    with pytest.raises((ValidationError, ValueError)):
        RuntimeManifest.model_validate(payload() | changes)


def test_explicit_cuda_contract() -> None:
    value = RuntimeManifest.model_validate(
        payload() | {"device": "cuda:0", "gpu_count": 1}
    )
    assert value.device == "cuda:0"
    assert value.gpu_count == 1
