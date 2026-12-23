from __future__ import annotations

import pandas as pd
import pytest

from loto.evaluation.metric_registry import REQUIRED_BASELINE_IDS
from loto.evaluation.protocol_v2 import IdentityRef
from loto.evaluation.runtime_baselines import predict_required_baselines
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.game.geometry import geometry_for, known_games


def inputs(game: str):
    geometry = geometry_for(game)
    row = list(range(geometry.value_min, geometry.value_min + geometry.positions))
    frame = pd.DataFrame([row] * 20, columns=geometry.column_names())
    manifest = RuntimeManifest(
        game=game,
        series_id=geometry.column_names()[0],
        model_id="fixture",
        model_revision="a" * 40,
        dataset=IdentityRef(identity="fixture", sha256="b" * 64),
        protocol_hash="c" * 64,
        feature_hash="d" * 64,
        environment_hash="e" * 64,
        parameter_hash="f" * 64,
        git_commit="a" * 40,
        mode="univariate",
        fold_id="fold-1",
        seed=42,
        train_start=0,
        train_end=20,
        test_start=20,
        horizon=1,
        development_rows=21,
        device="cpu",
        cpu_count=1,
        gpu_count=0,
        wall_time_seconds=60,
    )
    return manifest, frame


@pytest.mark.parametrize("game", [g for g in known_games() if g != "bingo5"])
def test_all_required_baselines(game):
    manifest, history = inputs(game)
    first = predict_required_baselines(manifest, history)
    assert tuple(first) == REQUIRED_BASELINE_IDS
    assert first == predict_required_baselines(manifest, history)
    for outcome in first.values():
        geometry_for(game).validate_outcome(outcome)


def test_bingo5_is_blocked_until_geometry_integration():
    manifest, history = inputs("bingo5")
    with pytest.raises(ValueError, match="Bingo5"):
        predict_required_baselines(manifest, history)


@pytest.mark.parametrize("case", ["short", "missing", "fractional", "nan", "illegal"])
def test_invalid_history(case):
    manifest, history = inputs("mini")
    if case == "short":
        history = history.iloc[:-1]
    elif case == "missing":
        history = history.iloc[:, 1:]
    else:
        history = history.astype(float)
        history.iloc[0, 0] = {"fractional": 1.5, "nan": float("nan"), "illegal": -1}[case]
    with pytest.raises(ValueError):
        predict_required_baselines(manifest, history)
