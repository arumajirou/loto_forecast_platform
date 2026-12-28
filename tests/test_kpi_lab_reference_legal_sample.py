"""T-5183 (issue 498): the reference selection sample follows each game's rules."""

from __future__ import annotations

import re
from typing import Any

import numpy as np
import pytest

from loto.combinatorics.estimate import uniform_outcomes
from loto.game.geometry import geometry_for
from loto.kpi_lab import arms
from loto.kpi_lab.arms import build_reference_arm

GAMES = ("mini", "loto6", "loto7", "bingo5", "numbers3", "numbers4")
HEX64 = re.compile(r"[0-9a-f]{64}")


def _sealed(game: str, seed: int, n: int = 40) -> np.ndarray:
    return uniform_outcomes(game, n_samples=n, seed=seed)


def test_bingo5_full_cover_is_recorded_as_1() -> None:
    result = build_reference_arm(
        game="bingo5",
        n_tickets=256,
        sealed_draws=_sealed("bingo5", 5, 60),
        seed=1,
        n_monte_carlo=100,
    )
    params = result.parameters
    chosen = params["chosen_construction"]
    assert params["candidate_coverage"][chosen] == 1.0


def test_loto6_choice_is_lattice_and_score_in_range() -> None:
    result = build_reference_arm(
        game="loto6",
        n_tickets=1000,
        sealed_draws=_sealed("loto6", 3, 80),
        seed=1,
        n_monte_carlo=100,
    )
    params = result.parameters
    assert params["chosen_construction"] == "lattice"
    score = params["candidate_coverage"]["lattice"]
    assert 0.10 <= score <= 0.14


def test_selection_sample_rows_are_legal_for_every_game(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[np.ndarray] = []

    def spy(game: str, **kwargs: Any) -> np.ndarray:
        arr = uniform_outcomes(game, **kwargs)
        captured.append(np.asarray(arr))
        return arr

    monkeypatch.setattr(arms, "uniform_outcomes", spy, raising=False)
    for game in GAMES:
        build_reference_arm(
            game=game,
            n_tickets=12,
            sealed_draws=_sealed(game, 2, 20),
            seed=4,
            n_monte_carlo=50,
        )
    assert len(captured) == len(GAMES)
    for game, arr in zip(GAMES, captured, strict=True):
        geo = geometry_for(game)
        assert arr.shape[1] == geo.positions
        for row in arr:
            geo.validate_outcome(tuple(int(v) for v in row))


def test_sealed_draws_do_not_change_choice_or_tickets() -> None:
    a = build_reference_arm(
        game="numbers3",
        n_tickets=27,
        sealed_draws=_sealed("numbers3", 1),
        seed=7,
        n_monte_carlo=100,
    )
    b = build_reference_arm(
        game="numbers3",
        n_tickets=27,
        sealed_draws=_sealed("numbers3", 2),
        seed=7,
        n_monte_carlo=100,
    )
    assert a.parameters["chosen_construction"] == b.parameters["chosen_construction"]
    assert a.tickets == b.tickets


def test_parameters_record_tickets_sha256() -> None:
    sealed = _sealed("numbers3", 9, 20)
    a = build_reference_arm(
        game="numbers3",
        n_tickets=27,
        sealed_draws=sealed,
        seed=7,
        n_monte_carlo=50,
    )
    b = build_reference_arm(
        game="numbers3",
        n_tickets=27,
        sealed_draws=sealed,
        seed=7,
        n_monte_carlo=50,
    )
    big = build_reference_arm(
        game="numbers3",
        n_tickets=60,
        sealed_draws=sealed,
        seed=7,
        n_monte_carlo=50,
    )
    ha = a.parameters["tickets_sha256"]
    assert isinstance(ha, str) and HEX64.fullmatch(ha)
    assert ha == b.parameters["tickets_sha256"]
    assert big.parameters["tickets_sha256"] != ha
