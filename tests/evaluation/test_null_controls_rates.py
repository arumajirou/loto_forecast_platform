"""REQ-018: error rates of the negative controls on six games of uniform data."""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

import numpy as np
import pandas as pd
import pytest

from loto.combinatorics.estimate import uniform_outcomes
from loto.evaluation.null_controls import CONTROL_KINDS, ControlConfig, run_controls
from loto.evaluation.theory_general import position_pmf, theoretical_bounds
from loto.game.geometry import geometry_for, known_games

RUNS = 100
ROWS = 420


def _history(game: str, seed: int) -> pd.DataFrame:
    frame = pd.DataFrame(
        uniform_outcomes(game, n_samples=ROWS, seed=seed), columns=geometry_for(game).column_names()
    )
    frame.insert(0, "draw_date", pd.date_range("2020-01-01", periods=ROWS, freq="D"))
    frame.insert(0, "draw_no", np.arange(1, ROWS + 1))
    return frame


def _alternative(game: str) -> tuple[int, ...]:
    """Best constant that differs from the baseline in every position.

    It equals the baseline's true hit rate in digit games and Bingo5 and is slightly worse in the
    other three games, where no equally good constant exists.
    """
    baseline = theoretical_bounds(game).tau_prediction
    values = []
    for slot, centre in enumerate(baseline, start=1):
        pmf = position_pmf(geometry_for(game))[slot]
        window = {v: sum(pmf.get(v + step, 0) for step in (-1, 0, 1)) for v in pmf if pmf[v]}
        values.append(max((v for v in window if v != centre), key=lambda v: (window[v], v)))
    return tuple(values)


def _no_skill(game: str):
    values = np.asarray(_alternative(game), dtype=float)

    def forecast(histories: Sequence[pd.DataFrame]) -> np.ndarray:
        return np.tile(values, (len(histories), 1))

    return forecast


def _one_run(run: int) -> tuple[bool, dict[str, dict[str, bool]]]:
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
    return bool(report.tripped), report.known_leak_detected


@pytest.mark.parametrize("game", known_games())
def test_no_skill_forecast_differs_from_baseline(game: str) -> None:
    baseline = theoretical_bounds(game).tau_prediction
    assert all(a != b for a, b in zip(_alternative(game), baseline, strict=True))


def test_simulated_error_rates() -> None:
    """Detection is asserted per run (any game); the per-game rates are printed as evidence."""
    with ProcessPoolExecutor(max_workers=4, mp_context=get_context("spawn")) as pool:
        results = list(pool.map(_one_run, range(RUNS)))
    assert len(results) == RUNS
    tripped = sum(flag for flag, _ in results) / RUNS
    per_run = [
        all(any(found[game][kind] for game in found) for kind in CONTROL_KINDS)
        for _, found in results
    ]
    detected = sum(per_run) / RUNS
    simulation_error = 2.33 * (0.05 * 0.95 / RUNS) ** 0.5
    print(f"tripped={tripped:.4f} detected_in_any_game={detected:.4f} runs={RUNS}")
    for game in known_games():
        rate = sum(all(found[game].values()) for _, found in results) / RUNS
        print(f"detected_in_{game}={rate:.4f}")
    assert tripped <= 0.05 + simulation_error
    assert detected >= 0.90
