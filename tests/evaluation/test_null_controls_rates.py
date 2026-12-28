"""REQ-018: error rates of the negative controls on six games of uniform data."""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

import numpy as np
import pandas as pd

from loto.combinatorics.estimate import uniform_outcomes
from loto.evaluation.null_controls import ControlConfig, run_controls
from loto.evaluation.theory_general import theoretical_bounds
from loto.game.geometry import geometry_for, known_games

RUNS = 60
ROWS = 220


def _history(game: str, seed: int) -> pd.DataFrame:
    frame = pd.DataFrame(
        uniform_outcomes(game, n_samples=ROWS, seed=seed), columns=geometry_for(game).column_names()
    )
    frame.insert(0, "draw_date", pd.date_range("2020-01-01", periods=ROWS, freq="D"))
    frame.insert(0, "draw_no", np.arange(1, ROWS + 1))
    return frame


def _no_skill(game: str):
    """Least favourable no-skill forecast: as good as the baseline on average, not identical."""
    geometry = geometry_for(game)
    values = theoretical_bounds(game).tau_prediction
    if geometry.family == "digits":
        values = (7,) * geometry.positions

    def forecast(histories: Sequence[pd.DataFrame]) -> np.ndarray:
        return np.tile(np.asarray(values, dtype=float), (len(histories), 1))

    return forecast


def _one_run(run: int) -> tuple[bool, bool]:
    config = ControlConfig(
        holdout_size=0,
        min_train=20,
        n_boot=2000,
        seeds=(3 * run + 1, 3 * run + 2, 3 * run + 3),
    )
    histories = {
        game: _history(game, seed=10_000 + 10 * run + index)
        for index, game in enumerate(known_games())
    }
    report = run_controls(histories, _no_skill, "no-skill", config)
    return report.status == "TRIPPED", all(report.known_leak_detected.values())


def test_simulated_error_rates() -> None:
    with ProcessPoolExecutor(max_workers=4, mp_context=get_context("spawn")) as pool:
        results = list(pool.map(_one_run, range(RUNS)))
    assert len(results) == RUNS
    tripped = sum(flag for flag, _ in results) / RUNS
    detected = sum(flag for _, flag in results) / RUNS
    simulation_error = 2.33 * (0.05 * 0.95 / RUNS) ** 0.5
    print(f"tripped={tripped:.4f} detected={detected:.4f} runs={RUNS}")
    assert tripped <= 0.05 + simulation_error
    assert detected >= 0.90
