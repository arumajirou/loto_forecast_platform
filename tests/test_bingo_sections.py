from itertools import product

import numpy as np
import pytest

from loto.combinatorics.bounds import neighbourhood_size
from loto.evaluation.theory_general import theoretical_bounds
from loto.evaluation.unified_campaign import (
    _baseline_prediction,
    _decode_candidate_probability_matrix,
    _normalise_development,
    _slot_candidate_rows,
)
from loto.evaluation.unified_campaign_cli import _synthetic
from loto.game.geometry import geometry_for
from loto.probabilistic.decoder import decode_select_distribution

g = geometry_for("bingo5")
center = list(range(3, 41, 5))


def test_all_outcomes():
    domains = [g.slot_values(i) for i in range(8)]
    assert domains == [range(i, i + 5) for i in range(1, 41, 5)]
    outcomes = np.array(list(product(*domains)), dtype=np.int16)
    assert len(outcomes) == g.outcome_space == 390625
    assert all(g.is_legal(row) for row in outcomes.tolist())
    error = np.abs(outcomes - center)
    assert np.all((error <= 1).mean(axis=0) == 0.6)
    assert (error <= 1).all(axis=1).mean() == 0.01679616
    assert neighbourhood_size(center, g) == 6561
    theory = theoretical_bounds(g)
    assert error.mean() == theory.mae_floor == 1.2
    assert (error**2).mean() == theory.mse_floor == 2
    assert theory.rmse_floor == pytest.approx(2**0.5)
    assert theory.all_positions_within_tau == pytest.approx(0.01679616)


@pytest.mark.parametrize("bad", [0, 6, True, 1.2, "1", None])
def test_invalid(bad):
    assert not g.is_legal([bad, *center[1:]])


def test_campaign():
    frame = _synthetic("bingo5", 80, 2)
    _normalise_development(frame, g)
    for name in ("random", "fixed", "mean", "median", "last", "frequency", "statistical_ar1"):
        pred = _baseline_prediction(name, frame, g, seed=21, target_index=80)
        assert g.is_legal(pred.astype(int).tolist())
    query = _slot_candidate_rows(frame, g, (3,), query_only=True)
    assert query.candidate_number.tolist() == list(range(1, 41))
    pred, _ = _decode_candidate_probability_matrix(np.ones((8, 5)), g, tau=1)
    assert pred.tolist() == center
    frame["n1"] = 1.25
    with pytest.raises(ValueError):
        _normalise_development(frame, g)


def test_support():
    with pytest.raises(ValueError):
        decode_select_distribution(np.ones((8, 40)), g)
    for i in range(5):
        assert decode_select_distribution(np.tile(np.eye(5)[i], (8, 1)), g) == list(
            range(1 + i, 41, 5)
        )


def test_section_callers():
    from loto.combinatorics.designs import offset_lattice_pool
    from loto.evaluation.metrics import evaluate_outcomes
    from loto.orchestration.research_v3 import _legalise
    from loto.reconciliation.hierarchy import build_number_hierarchy

    assert build_number_hierarchy(g).n_bottom == 40
    assert g.is_legal(_legalise(np.ones((1, 8)), g)[0].astype(int).tolist())
    with pytest.raises(ValueError):
        evaluate_outcomes(np.array([[1.9, *center[1:]]]), np.array([center]), g)
    for tau in (3, 4):
        pool, _ = offset_lattice_pool(g.key, tolerance=tau, limit=20)
        assert pool and all(g.is_legal(x) for x in pool)
    with pytest.raises(ValueError):
        offset_lattice_pool(g.key, tolerance=-1, limit=20)
    row = np.tile([0, 1, 3, 2, 1], (8, 1))
    assert decode_select_distribution(row, g, objective="within_tau") == center
