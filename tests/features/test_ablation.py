from __future__ import annotations

from dataclasses import replace

import pytest

from loto.features.ablation import AblationArm, compare_ablation

BASE = AblationArm(
    "base", "a" * 64, "b" * 40, (), (("fold1", 1, "1"), ("fold2", 1, "2")), (0.0, 4.0)
)
CANDIDATE = replace(BASE, name="lag", feature_names=("lag_1",), predictions=(1.0, 2.0))


def test_paired_metrics() -> None:
    result = compare_ablation(BASE, CANDIDATE, actuals=(2.0, 2.0))
    assert result["baseline_hit_at_1"] == 0
    assert result["candidate_hit_at_1"] == 1
    assert result["delta_hit_at_1"] == 1
    assert result["candidate_mae"] == 0.5
    assert result["candidate_mse"] == 0.5
    assert result["candidate_rmse"] == pytest.approx(0.5**0.5)


@pytest.mark.parametrize("case", ["keys", "protocol", "model", "features", "nan", "length"])
def test_incomparable_arms_rejected(case: str) -> None:
    changes = {
        "keys": {"keys": tuple(reversed(CANDIDATE.keys))},
        "protocol": {"protocol_hash": "other"},
        "model": {"model_revision": "other"},
        "features": {"feature_names": ()},
        "nan": {"predictions": (float("nan"), 2.0)},
        "length": {"predictions": (1.0,)},
    }
    with pytest.raises(ValueError):
        compare_ablation(BASE, replace(CANDIDATE, **changes[case]), actuals=(2.0, 2.0))
