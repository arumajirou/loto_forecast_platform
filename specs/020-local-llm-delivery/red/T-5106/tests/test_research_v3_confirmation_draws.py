"""T-5106 (issue #490): freeze the candidate on the first half; PACE updates per draw."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd
import pytest

from loto.game.geometry import GameGeometry, geometry_for
from loto.orchestration import research_v3
from loto.orchestration.research_v3 import (
    PositionPredictor,
    ResearchConfig,
    ResearchOutcome,
    run_research,
)

MINI: GameGeometry = geometry_for("mini")
N_TEST: int = 20
HALF: int = N_TEST // 2
N_TRAIN: int = 5
ACT: np.ndarray = np.array([10.0, 12.0, 14.0, 16.0, 18.0])
MISS: np.ndarray = ACT + 2.0
TRAIN_ROW: np.ndarray = np.array([20.0, 21.0, 22.0, 23.0, 24.0])


def _frame() -> pd.DataFrame:
    rows = np.vstack([np.tile(TRAIN_ROW, (N_TRAIN, 1)), np.tile(ACT, (N_TEST, 1))])
    return pd.DataFrame(rows, columns=MINI.column_names())


def _config() -> ResearchConfig:
    return ResearchConfig(
        game="mini",
        folds=1,
        test_size=N_TEST,
        min_train_size=N_TRAIN,
        gap=0,
        holdout_size=0,
        run_sentinel=False,
        n_boot=10,
    )


def _make_predictor(hit_selection: bool, hit_confirmation: bool) -> PositionPredictor:
    def predict(train: pd.DataFrame, geometry: GameGeometry, n_test: int) -> np.ndarray:
        del train
        cut = n_test // 2
        pred = np.empty((n_test, geometry.positions), dtype=float)
        pred[:cut] = ACT if hit_selection else MISS
        pred[cut:] = ACT if hit_confirmation else MISS
        return pred

    return predict


def _predictors() -> dict[str, PositionPredictor]:
    return {
        "aaa_first": _make_predictor(True, False),
        "zzz_second": _make_predictor(False, True),
    }


@pytest.fixture
def spy_run(monkeypatch: pytest.MonkeyPatch) -> tuple[ResearchOutcome, dict[str, Any]]:
    captured: dict[str, Any] = {}

    def spy(
        frozen_candidate_id: str,
        selection_draw_ids: Sequence[int],
        confirmation_draw_ids: Sequence[int],
        candidate_hits: np.ndarray,
        champion_hits: np.ndarray,
        *,
        alpha: float = 0.05,
        chunk_size: int = 10,
    ) -> dict[str, Any]:
        del alpha, chunk_size
        captured["frozen_candidate_id"] = frozen_candidate_id
        captured["selection_draw_ids"] = tuple(selection_draw_ids)
        captured["confirmation_draw_ids"] = tuple(confirmation_draw_ids)
        captured["candidate_hits"] = candidate_hits
        captured["champion_hits"] = champion_hits
        return {"n": 0, "e_value": 1.0, "decision": "COLLECTING", "candidate": frozen_candidate_id}

    monkeypatch.setattr(research_v3, "confirm_frozen_candidate", spy)
    outcome = run_research(_frame(), _config(), _predictors())
    return outcome, captured


def test_confirm_frozen_candidate_updates_once_per_confirmation_draw() -> None:
    candidate = np.zeros((40, MINI.positions), dtype=bool)
    candidate[:20] = True
    champion = ~candidate
    state = research_v3.confirm_frozen_candidate(
        "cand", tuple(range(20)), tuple(range(20, 40)), candidate, champion
    )
    assert state["n"] == 20
    assert state["e_value"] < 1.0
    assert state["e_value"] == pytest.approx(0.5625)


def test_run_research_passes_one_hit_row_per_draw(
    spy_run: tuple[ResearchOutcome, dict[str, Any]],
) -> None:
    _outcome, captured = spy_run
    cand = captured["candidate_hits"]
    champ = captured["champion_hits"]
    assert cand.ndim == 2
    assert champ.ndim == 2
    assert cand.shape == (N_TEST, MINI.positions)
    assert champ.shape == (N_TEST, MINI.positions)
    assert bool(cand[:HALF].all())
    assert not bool(cand[HALF:].any())


def test_frozen_candidate_is_the_selection_half_winner(
    spy_run: tuple[ResearchOutcome, dict[str, Any]],
) -> None:
    _outcome, captured = spy_run
    assert captured["frozen_candidate_id"] == "aaa_first"


def test_pace_entry_records_split_and_candidate_hash() -> None:
    outcome = run_research(_frame(), _config(), _predictors())
    pace = outcome.pace
    assert "candidate" in pace
    assert "selection_draws" in pace
    assert "confirmation_draws" in pace
    assert "candidate_sha256" in pace
    assert "protocol_hash" in pace
    assert tuple(pace["selection_draws"]) == tuple(range(HALF))
    assert tuple(pace["confirmation_draws"]) == tuple(range(HALF, N_TEST))
    assert len(str(pace["candidate_sha256"])) == 64
