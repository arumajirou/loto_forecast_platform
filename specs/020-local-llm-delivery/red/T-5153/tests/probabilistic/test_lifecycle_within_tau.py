"""T-5153 (issue 495): lifecycle decodes per-position probabilities with WITHIN_TAU."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from loto.game.geometry import geometry_for
from loto.probabilistic import lifecycle
from loto.probabilistic.contracts import ProbabilisticRunConfig
from loto.probabilistic.dataset import DatasetBundle
from loto.probabilistic.decoder import decode_select_positions
from loto.probabilistic.native import NativePosterior

MINI = geometry_for("mini")
MODEL_SELECT = "pp-conditional-bernoulli-fixed-k"
MODEL_DIGITS = "pp-static-dirichlet-categorical"
MINI_VALUES = np.array([[1 + i, 8 + i, 15 + i, 21 + i, 26 + i] for i in range(6)])
NUMBERS_VALUES = np.array([[3, 7, 4], [8, 2, 9], [1, 5, 6], [4, 7, 0]], dtype=int)
BINGO_VALUES = np.array([[5 * s + 2 + i % 3 for s in range(8)] for i in range(6)])


def _mini_positional_rows() -> np.ndarray:
    """P(4)=0.4, P(7)=P(8)=P(9)=0.2; centres 20/23/26/29 with 0.25/0.5/0.25."""
    rows = np.zeros((MINI.positions, MINI.universe_size), dtype=float)
    rows[0, [3, 6, 7, 8]] = [0.4, 0.2, 0.2, 0.2]
    for position, center in enumerate([20, 23, 26, 29], start=1):
        rows[position, center - 2 : center + 1] = [0.25, 0.5, 0.25]
    return rows


def _single_candidate_row() -> np.ndarray:
    row = np.zeros((1, MINI.universe_size), dtype=float)
    row[0, [9, 10, 11, 19, 20, 29]] = [0.28, 0.12, 0.28, 0.22, 0.06, 0.04]
    return row


def _numbers_rows() -> np.ndarray:
    rows = np.zeros((3, 10), dtype=float)
    rows[0, [3, 4, 5, 6]] = [0.20, 0.31, 0.20, 0.29]
    rows[1, [7, 8, 9]] = [0.5, 0.3, 0.2]
    rows[2, [0, 4, 5, 6]] = [0.20, 0.32, 0.20, 0.28]
    return rows


def _bingo_rows() -> np.ndarray:
    rows = np.zeros((8, 40), dtype=float)
    for slot, value in enumerate([3, 8, 13, 18, 23, 28, 33, 38]):
        rows[slot, value - 1] = 0.8
        rows[slot, value - 3] = 0.2
    return rows


def _config(game: str, model_id: str) -> ProbabilisticRunConfig:
    return ProbabilisticRunConfig.model_validate({"games": [game], "models": [model_id]})


def _bundle(game: str, values: np.ndarray) -> DatasetBundle:
    geometry = geometry_for(game)
    frame = pd.DataFrame(values, columns=geometry.column_names())
    frame.insert(0, "draw_no", np.arange(1, len(values) + 1))
    return DatasetBundle(
        game=game,
        geometry=geometry,
        frame=frame,
        values=values,
        draw_ids=tuple(f"d{index + 1}" for index in range(len(values))),
        data_version="toy-fixed",
        feature_set_hash="toy-hash",
    )


def _run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    game: str,
    model_id: str,
    target_mode: str,
    draws: np.ndarray,
    values: np.ndarray,
) -> list[int]:
    geometry = geometry_for(game)
    trial = SimpleNamespace(
        trial_id=f"{game}-{target_mode}",
        model_id=model_id,
        target_mode=target_mode,
        backend="builtin",
        inference_profile_id=None,
        seed=7,
        family=geometry.family,
        game=game,
    )
    posterior = NativePosterior(
        model_id=model_id,
        backend="builtin",
        family=geometry.family,
        target_mode=target_mode,
        game=game,
        probability_draws=np.asarray(draws)[np.newaxis, ...],
    )
    fake = SimpleNamespace(execute=lambda *_args, **_kwargs: posterior)
    monkeypatch.setattr(lifecycle, "get_backend", lambda _name: fake)
    bundle = _bundle(game, values)
    config = _config(game, model_id)
    result = lifecycle.run_trial(trial=trial, bundle=bundle, config=config, output_dir=tmp_path)
    assert result.status == "PASS"
    return result.point_prediction


def test_mini_positional_probabilities_decode_with_within_tau(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    predicted = _run(
        monkeypatch,
        tmp_path,
        game="mini",
        model_id=MODEL_SELECT,
        target_mode="select_position_inclusion",
        draws=_mini_positional_rows(),
        values=MINI_VALUES,
    )
    assert predicted == [8, 20, 23, 26, 29]


def test_single_row_select_model_keeps_most_likely_numbers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    row = _single_candidate_row()
    inclusion = _run(
        monkeypatch,
        tmp_path,
        game="mini",
        model_id=MODEL_SELECT,
        target_mode="select_candidate_inclusion",
        draws=row,
        values=MINI_VALUES,
    )
    positional = _run(
        monkeypatch,
        tmp_path,
        game="mini",
        model_id=MODEL_SELECT,
        target_mode="select_position_inclusion",
        draws=row,
        values=MINI_VALUES,
    )
    assert inclusion == [10, 11, 12, 20, 21]
    assert positional == [10, 11, 12, 20, 21]


def test_numbers_and_bingo5_results_do_not_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    numbers = _run(
        monkeypatch,
        tmp_path,
        game="numbers3",
        model_id=MODEL_DIGITS,
        target_mode="digit_categorical",
        draws=_numbers_rows(),
        values=NUMBERS_VALUES,
    )
    assert numbers == [4, 7, 4]
    bingo = _run(
        monkeypatch,
        tmp_path,
        game="bingo5",
        model_id=MODEL_DIGITS,
        target_mode="select_position_categorical",
        draws=_bingo_rows(),
        values=BINGO_VALUES,
    )
    assert bingo == [3, 8, 13, 18, 23, 28, 33, 38]


def test_decode_select_positions_keeps_map_behaviour() -> None:
    assert decode_select_positions(_mini_positional_rows(), MINI) == [4, 20, 23, 26, 29]
    assert decode_select_positions(_single_candidate_row(), MINI) == [10, 11, 12, 20, 21]
