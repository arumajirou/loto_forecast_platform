"""T-5181 (issue 498): reference designs return exactly the requested ticket count,
and the ``1, 4, 7, 9`` digit design covers every Numbers3 / Numbers4 outcome."""

from __future__ import annotations

from itertools import product

import numpy as np

from loto.combinatorics.designs import full_cover_pool, lattice_pool
from loto.game.geometry import geometry_for

COVER_DIGITS: tuple[int, ...] = (1, 4, 7, 9)


def test_lattice_pool_fills_numbers3_to_the_requested_size() -> None:
    pool, spec = lattice_pool("numbers3", tolerance=1, limit=100)
    geometry = geometry_for("numbers3")
    assert len(pool) == 100
    assert spec.n_tickets == 100
    assert all(geometry.is_legal(list(ticket)) for ticket in pool)
    assert len(set(pool)) == 100


def test_lattice_pool_fills_loto7_past_the_792_cell_centres() -> None:
    pool, spec = lattice_pool("loto7", tolerance=1, limit=1000)
    geometry = geometry_for("loto7")
    assert len(pool) == 1000
    assert spec.n_tickets == 1000
    assert all(geometry.is_legal(list(ticket)) for ticket in pool)
    assert len(set(pool)) == 1000


def test_full_cover_pool_for_numbers3_covers_all_1000_outcomes() -> None:
    pool, spec = full_cover_pool("numbers3")
    assert len(pool) == 64
    assert spec.n_tickets == 64
    assert spec.construction == "full_cover"
    assert set(pool) == set(product(COVER_DIGITS, repeat=3))
    geometry = geometry_for("numbers3")
    outcomes = np.array(list(product(*(geometry.slot_values(i) for i in range(3)))), dtype=np.int16)
    assert outcomes.shape == (1000, 3)
    covered = np.zeros(1000, dtype=bool)
    for ticket in pool:
        covered |= np.all(np.abs(outcomes - np.array(ticket, dtype=np.int16)) <= 1, axis=1)
    assert covered.mean() == 1.0


def test_full_cover_pool_for_numbers4_covers_all_10000_outcomes() -> None:
    pool, spec = full_cover_pool("numbers4")
    assert len(pool) == 256
    assert spec.n_tickets == 256
    assert spec.construction == "full_cover"
    assert set(pool) == set(product(COVER_DIGITS, repeat=4))
    geometry = geometry_for("numbers4")
    outcomes = np.array(list(product(*(geometry.slot_values(i) for i in range(4)))), dtype=np.int16)
    assert outcomes.shape == (10000, 4)
    covered = np.zeros(10000, dtype=bool)
    for ticket in pool:
        covered |= np.all(np.abs(outcomes - np.array(ticket, dtype=np.int16)) <= 1, axis=1)
    assert covered.mean() == 1.0
