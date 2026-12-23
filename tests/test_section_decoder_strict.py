from __future__ import annotations

import numpy as np
import pytest

from loto.game.geometry import geometry_for
from loto.probabilistic.decoder import (
    DecodeObjective,
    decode_select_distribution,
    validate_positional_probabilities,
)

# DIRECT_UTILITY takes a utility surface instead of a mass and is rejected for sections.
PMF_OBJECTIVES = [item for item in DecodeObjective if item is not DecodeObjective.DIRECT_UTILITY]


@pytest.mark.parametrize("objective", PMF_OBJECTIVES)
def test_local_and_dense_section_mass_agree(objective: DecodeObjective) -> None:
    geometry = geometry_for("bingo5")
    local = np.tile([0.0, 1.0, 2.0, 3.0, 0.0], (geometry.positions, 1))
    dense = validate_positional_probabilities(local, geometry)
    assert dense.shape == (geometry.positions, geometry.universe_size)
    assert np.count_nonzero(dense) == 3 * geometry.positions
    result = decode_select_distribution(local, geometry, objective=objective)
    assert result == decode_select_distribution(dense, geometry, objective=objective)
    geometry.validate_outcome(result)


@pytest.mark.parametrize("bad", [1e-20, -1.0, np.nan, np.inf])
def test_section_rejects_outside_mass(bad: float) -> None:
    geometry = geometry_for("bingo5")
    dense = validate_positional_probabilities(
        np.ones((geometry.positions, geometry.slot_width)), geometry
    )
    dense[0, geometry.slot_width] = bad
    with pytest.raises(ValueError):
        decode_select_distribution(dense, geometry)


@pytest.mark.parametrize("dtype", [complex, str, bool])
def test_nonreal_section_input_rejected(dtype) -> None:
    geometry = geometry_for("bingo5")
    with pytest.raises(ValueError, match="real numeric"):
        decode_select_distribution(
            np.ones((geometry.positions, geometry.slot_width), dtype=dtype), geometry
        )


def test_select_map_rejects_impossible_support() -> None:
    geometry = geometry_for("mini")
    mass = np.zeros((geometry.positions, geometry.universe_size))
    mass[:, 0] = 1.0
    with pytest.raises(ValueError, match="no legal outcome"):
        decode_select_distribution(mass, geometry)
