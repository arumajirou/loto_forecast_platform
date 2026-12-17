from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from loto.game.geometry import geometry_for, known_games
from loto.probabilistic.dataset import bundle_from_frame, load_dataset, synthetic_dataset
from loto.probabilistic.decoder import (
    build_within_tau_utility,
    decode_select_distribution,
    decode_select_positions,
    validate_positional_probabilities,
)
from loto.probabilistic.pmf import InvalidProbability


@pytest.mark.parametrize("encoding", ["utf-8-sig", "cp932"])
def test_bingo_csv_preserves_integral_tokens(tmp_path, encoding):
    path = tmp_path / "bingo.csv"
    header = ",".join(f"number{i}" for i in range(1, 9))
    row = ",".join(str(i) + ".0" for i in range(1, 41, 5))
    path.write_text(f"draw_no,{header}\n001,{row}\n", encoding=encoding)
    bundle = load_dataset(path, "bingo5")
    assert bundle.draw_ids == ("001",)
    assert bundle.values.tolist() == [list(range(1, 41, 5))]
    assert bundle.position_tokens is None and bundle.joint_tokens is None
    assert bundle.candidate_indicator is None


@pytest.mark.parametrize("bad", [True, "1.00000000000000000001", "6", 1.25, np.inf])
def test_bingo_rejects_invalid_value(bad):
    g = geometry_for("bingo5")
    row = [bad, *range(6, 41, 5)]
    frame = pd.DataFrame([row], columns=g.column_names(), dtype=object)
    with pytest.raises(ValueError):
        bundle_from_frame(frame, game="bingo5")


@pytest.mark.parametrize("game", known_games())
def test_synthetic_rows_are_legal(game):
    bundle = synthetic_dataset(game, rows=12, seed=17)
    assert all(bundle.geometry.is_legal(row) for row in bundle.values.tolist())


@pytest.mark.parametrize("objective", ["map", "within_tau"])
def test_bingo_compact_dense_equivalence(objective):
    g = geometry_for("bingo5")
    compact = np.tile([0.0, 1.0, 3.0, 2.0, 0.0], (g.positions, 1))
    dense = validate_positional_probabilities(compact, g)
    assert dense.shape == (g.positions, g.universe_size)
    assert decode_select_distribution(compact, g, objective=objective) == (
        decode_select_distribution(dense, g, objective=objective)
    )


@pytest.mark.parametrize("bad", [np.nan, np.inf, -1.0, 1e-20])
def test_bingo_outside_section_rejected(bad):
    g = geometry_for("bingo5")
    dense = np.array([g.candidate_mask(i) for i in range(g.positions)], dtype=float)
    dense[0, g.slot_width] = bad
    with pytest.raises(ValueError, match="outside section"):
        validate_positional_probabilities(dense, g)


@pytest.mark.parametrize("game", known_games())
def test_numpy_integer_tau(game):
    g = geometry_for(game)
    values = np.ones((g.positions, g.slot_width))
    utility = build_within_tau_utility(values, g, tau=np.int64(1000))
    assert utility.shape == (g.positions, g.universe_size)
    np.testing.assert_allclose(utility, 1.0)


@pytest.mark.parametrize("bad", [True, -1, 1.5])
def test_invalid_tau_rejected(bad):
    g = geometry_for("numbers3")
    with pytest.raises(ValueError):
        build_within_tau_utility(np.ones((g.positions, g.universe_size)), g, tau=bad)


@pytest.mark.parametrize("dtype", [complex, str, bool])
def test_candidate_inclusion_rejects_nonreal(dtype):
    g = geometry_for("mini")
    with pytest.raises(InvalidProbability):
        decode_select_positions(np.ones((1, g.universe_size), dtype=dtype), g)


def test_shared_mass_exception_and_overflow():
    g = geometry_for("bingo5")
    with pytest.raises(InvalidProbability):
        validate_positional_probabilities(np.full((g.positions, g.slot_width), 1e308), g)
