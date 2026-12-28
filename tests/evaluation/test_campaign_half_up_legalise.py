"""T-5105 (issue 490): campaign legalise rounds half up; protocol hash carries hit_rounding."""

from __future__ import annotations

import dataclasses

import numpy as np

from loto.evaluation.protocol import ProtocolSpec
from loto.evaluation.unified_campaign import _legalise as campaign_legalise
from loto.game.geometry import geometry_for
from loto.orchestration.research_v3 import _legalise as research_legalise

NUMBERS3 = geometry_for("numbers3")
MINI = geometry_for("mini")
HALF = np.array([0.5, 2.5, 4.5])
EDGE = np.array([-1.4, 0.6, 3.4, 5.6, 40.4])


def test_campaign_legalise_rounds_half_up() -> None:
    out = campaign_legalise(HALF, NUMBERS3)
    assert out.tolist() == [1, 3, 5]


def test_research_legalise_rounds_half_up() -> None:
    out = research_legalise(HALF.reshape(1, 3), NUMBERS3)
    assert out.tolist() == [[1, 3, 5]]


def _mini_spec() -> ProtocolSpec:
    return ProtocolSpec(
        game="mini",
        family="select",
        positions=5,
        universe_size=31,
        target_mode="hit_pm1",
        horizon=1,
        data_version="v1",
        development_rows=10,
        holdout_rows=5,
        folds=2,
        test_size=5,
        min_train_size=5,
        objective_primary="hit_pm1",
    )


def test_protocol_spec_hit_rounding_default_and_hash() -> None:
    base = _mini_spec()
    assert base.hit_rounding == "half_up_v1"
    assert base.canonical()["hit_rounding"] == "half_up_v1"
    other = dataclasses.replace(base, hit_rounding="raw_v0")
    assert base.hash != other.hash


def test_out_of_range_values_clip_and_mini_stays_ascending() -> None:
    campaign_row = campaign_legalise(EDGE, MINI)
    assert campaign_row.tolist() == [1, 2, 3, 6, 31]
    assert np.all(np.diff(campaign_row) > 0)
    research_row = research_legalise(EDGE.reshape(1, 5), MINI)
    assert research_row.tolist() == [[1, 2, 3, 6, 31]]
    assert np.all(np.diff(research_row[0]) > 0)
