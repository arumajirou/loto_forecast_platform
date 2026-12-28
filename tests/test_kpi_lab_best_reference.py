"""T-5182 (issue 498): the reference arm is chosen on uniform draws, frozen, count-locked."""

from __future__ import annotations

import itertools
from collections.abc import Sequence

import numpy as np
import pytest

from loto.combinatorics.designs import reference_pool
from loto.kpi_lab.arms import build_reference_arm, compare_arms

GAME = "numbers3"
N_TICKETS = 27
ALL_DRAWS = np.array(list(itertools.product(range(10), repeat=3)), dtype=np.int64)


def exact_coverage(
    draws: np.ndarray, tickets: Sequence[Sequence[int]], tolerance: int = 1
) -> float:
    """Hand enumeration: share of draws some ticket covers with every position within tol."""
    hits = 0
    for draw in draws:
        for ticket in tickets:
            if all(abs(int(t) - int(d)) <= tolerance for t, d in zip(ticket, draw, strict=False)):
                hits += 1
                break
    return hits / float(len(draws))


def test_selection_and_report_seeds_are_recorded_and_differ() -> None:
    result = build_reference_arm(
        game=GAME, n_tickets=N_TICKETS, sealed_draws=ALL_DRAWS, seed=7, n_monte_carlo=300
    )
    params = result.parameters
    assert isinstance(params["selection_seed"], int)
    assert isinstance(params["report_seed"], int)
    assert params["selection_seed"] != params["report_seed"]


def test_reference_beats_random_legal_candidate() -> None:
    result = build_reference_arm(
        game=GAME, n_tickets=N_TICKETS, sealed_draws=ALL_DRAWS, seed=11, n_monte_carlo=300
    )
    candidate, _ = reference_pool(
        GAME, n_tickets=N_TICKETS, construction="random_legal", tolerance=1, seed=7
    )
    ref_cov = exact_coverage(ALL_DRAWS, result.tickets)
    cand_cov = exact_coverage(ALL_DRAWS, candidate)
    assert ref_cov > cand_cov


def test_compare_arms_rejects_different_ticket_counts() -> None:
    small = build_reference_arm(
        game=GAME, n_tickets=27, sealed_draws=ALL_DRAWS, seed=3, n_monte_carlo=200
    )
    large = build_reference_arm(
        game=GAME, n_tickets=60, sealed_draws=ALL_DRAWS, seed=4, n_monte_carlo=200
    )
    with pytest.raises(ValueError, match="ticket"):
        compare_arms(small, large, ALL_DRAWS, tolerance=1)
