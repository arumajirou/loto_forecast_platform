"""T-5184 (issue 498): lattice filler covers fresh outcomes; full_cover joins the references."""

from __future__ import annotations

import itertools
from collections.abc import Sequence

import numpy as np
import pytest

from loto.combinatorics.designs import full_cover_pool, lattice_pool, reference_pool
from loto.combinatorics.estimate import uniform_outcomes
from loto.kpi_lab.arms import build_reference_arm

NUM3_DRAWS = np.array(list(itertools.product(range(10), repeat=3)), dtype=np.int64)
# bingo5 column i starts at 1 + 5*i; the 2nd and 4th value of each of the 8 columns.
BINGO5_COLUMN_VALUES = ((2, 4), (7, 9), (12, 14), (17, 19), (22, 24), (27, 29), (32, 34), (37, 39))


def coverage(draws: np.ndarray, tickets: Sequence[Sequence[int]], tolerance: int = 1) -> float:
    """Hand enumeration: share of draws some ticket covers at every position within tol."""
    covered = np.zeros(len(draws), dtype=bool)
    for ticket in tickets:
        row = np.asarray(ticket, dtype=np.int64)
        covered |= np.all(np.abs(draws - row) <= tolerance, axis=1)
    return float(covered.mean())


def test_loto7_filler_coverage_target() -> None:
    pool, spec = lattice_pool("loto7", limit=1000)
    assert len(pool) == 1000
    assert spec.n_tickets == 1000
    draws = uniform_outcomes("loto7", n_samples=8000, seed=2024)
    assert coverage(draws, pool) >= 0.178


def test_numbers3_full_cover_reference_pool_has_coverage_one() -> None:
    pool, spec = reference_pool("numbers3", n_tickets=64, construction="full_cover")
    assert len(pool) == 64
    assert spec.construction == "full_cover"
    assert coverage(NUM3_DRAWS, pool) == 1.0


def test_reference_arm_lists_full_cover_when_count_fits() -> None:
    result = build_reference_arm(
        game="numbers3", n_tickets=64, sealed_draws=NUM3_DRAWS, seed=5, n_monte_carlo=200
    )
    assert "full_cover" in result.parameters["candidate_coverage"]


def test_full_cover_rejected_when_ticket_count_does_not_fit() -> None:
    with pytest.raises(ValueError):
        reference_pool("numbers3", n_tickets=27, construction="full_cover")
    result = build_reference_arm(
        game="numbers3", n_tickets=27, sealed_draws=NUM3_DRAWS, seed=5, n_monte_carlo=200
    )
    assert "full_cover" not in result.parameters["candidate_coverage"]


def test_bingo5_full_cover_covers_all_uniform_draws() -> None:
    pool, spec = full_cover_pool("bingo5")
    assert len(pool) == 256
    assert spec.construction == "full_cover"
    assert set(pool) == set(itertools.product(*BINGO5_COLUMN_VALUES))
    draws = uniform_outcomes("bingo5", n_samples=4000, seed=31)
    assert coverage(draws, pool) == 1.0


def test_equal_arguments_give_equal_tickets() -> None:
    first, _ = lattice_pool("loto7", limit=1000)
    second, _ = lattice_pool("loto7", limit=1000)
    assert first == second
    digits = full_cover_pool("numbers3")[0]
    assert digits == full_cover_pool("numbers3")[0]
