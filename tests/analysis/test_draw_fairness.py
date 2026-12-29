"""T-5121 (issue 492): unordered-draw fairness tests with a Monte Carlo null."""

from __future__ import annotations

import numpy as np
import pytest
from loto.analysis.draw_fairness import (
    digit_p_values,
    fairness_p_values,
    section_p_values,
)

N_NUMBERS = 31
N_PICKS = 5
N_SIM = 99
MIN_P = 1.0 / (N_SIM + 1)
KEYS = ("counts", "pairs", "overlap", "adjacency")


def _fair_draws(n_draws: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    ranks = np.argsort(rng.random((n_draws, N_NUMBERS)), axis=1)[:, :N_PICKS]
    return np.sort(ranks + 1, axis=1)


def _shifted_draws(offsets: list[int]) -> np.ndarray:
    rows = [sorted((o + s) % N_NUMBERS + 1 for s in range(N_PICKS)) for o in offsets]
    return np.array(rows, dtype=int)


def _section_draws(n_draws: int) -> np.ndarray:
    rows: list[list[int]] = []
    for i in range(n_draws):
        sec = [21 + (i + j) % 5 for j in range(3)]
        rest = [(2 * i + 7 * j) % 50 + 31 for j in range(2)]
        rows.append(sorted(sec + rest))
    return np.array(rows, dtype=int)


def test_false_positives_on_fair_draws_match_five_percent() -> None:
    rates: list[float] = []
    for seed in range(60):
        values = fairness_p_values(
            _fair_draws(30, 5000 + seed), N_NUMBERS, N_PICKS, n_sim=N_SIM, seed=seed
        )
        assert tuple(values) == KEYS
        for p in values.values():
            scaled = p * (N_SIM + 1)
            assert abs(scaled - round(scaled)) < 1e-9
            assert 1 <= round(scaled) <= N_SIM + 1
        rates.append(sum(p < 0.05 for p in values.values()) / len(values))
    assert 0.0 <= float(np.mean(rates)) <= 0.15


def test_each_planted_bias_is_found_by_its_matching_test() -> None:
    tile = np.tile([1, 2, 3, 4, 5], (80, 1))
    counts = fairness_p_values(tile, N_NUMBERS, N_PICKS, n_sim=N_SIM, seed=1)
    assert counts["counts"] < 0.05

    pairs_draws = _shifted_draws([1, 1, 2, 2, 3, 3])
    pairs_draws[:, 0] = 1
    pairs_draws[:, 1] = 2
    pairs = fairness_p_values(pairs_draws, N_NUMBERS, N_PICKS, n_sim=N_SIM, seed=2)
    assert pairs["pairs"] < 0.05

    overlap = _shifted_draws([0, 0, 6, 6, 12, 12])
    assert fairness_p_values(overlap, N_NUMBERS, N_PICKS, n_sim=N_SIM, seed=3)["overlap"] < 0.05

    assert fairness_p_values(tile, N_NUMBERS, N_PICKS, n_sim=N_SIM, seed=4)["adjacency"] < 0.05


def test_extreme_bias_gives_the_minimum_p_value() -> None:
    values = fairness_p_values(
        np.tile([1, 2, 3, 4, 5], (100, 1)), N_NUMBERS, N_PICKS, n_sim=N_SIM, seed=5
    )
    assert all(p == MIN_P for p in values.values())


def test_bingo5_sections_and_numbers_digits_have_own_statistics() -> None:
    sections = section_p_values(_section_draws(80), 80, 8, n_sim=N_SIM, seed=8)
    assert len(sections) == 8
    assert sections[2] < 0.05

    rng = np.random.default_rng(7)
    digits = rng.integers(0, 10, size=(100, 4))
    digits[:, 1] = 7
    digit_values = digit_p_values(digits, 4, n_sim=N_SIM, seed=9)
    assert len(digit_values) == 4
    assert digit_values[1] < 0.05


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
