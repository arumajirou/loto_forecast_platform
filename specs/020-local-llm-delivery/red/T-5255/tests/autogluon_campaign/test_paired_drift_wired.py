"""T-5255 (issue 505): the v2 drift policy wires paired_drift_state into scoring."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from loto.autogluon_campaign import holdout_prospective_score as score_module
from loto.autogluon_campaign.holdout_prospective import (
    GeometryContract,
    SelectionEvidence,
    create_prediction_lock,
    score_prediction_lock,
    verify_scoring_output,
)

NOW = datetime(2026, 8, 6, 10, 0, tzinfo=UTC)
CANDIDATE = "TFT-known-past-static"
FUTURES_25 = tuple(range(15, 40))
# Actuals (0,3,6); baseline_median=(1,4,7) hits all (dist 1<=1). MISS/HIT vs actuals:
MISS = (6.0, 7.0, 8.0)  # distance 6/4/2: misses every position
HIT = (0.0, 3.0, 6.0)  # equals actuals: hits every position
SELECTION = SelectionEvidence(
    selection_id="oof-selection-v1",
    selected_candidate_id=CANDIDATE,
    model_seeds=(1, 2, 3),
    selection_source_sha256="a" * 64,
    automatic_selection=False,
)
HISTORY = [{"draw_id": i, "n1": i % 3, "n2": 3 + i % 3, "n3": 6 + i % 3} for i in range(1, 13)]
HOLDOUT_ACTUALS = [
    {"draw_id": 13, "n1": 2, "n2": 5, "n3": 8},
    {"draw_id": 14, "n1": 2, "n2": 5, "n3": 8},
]


def geometry(horizon: int) -> GeometryContract:
    return GeometryContract(
        game_id="numbers3",
        position_columns=("n1", "n2", "n3"),
        candidate_min=0,
        candidate_max=9,
        selection_count=3,
        horizon=horizon,
        allow_duplicates=False,
        sort_policy="ascending",
    )


def _row(seed: int, draw: int, values: tuple[float, ...]) -> dict[str, Any]:
    return {"candidate_id": CANDIDATE, "seed": seed, "draw_id": draw, "values": values}


def _prospective_lock(
    root: Path, futures: tuple[int, ...], values_by_draw: dict[int, tuple[float, ...]]
) -> Path:
    holdout = root / "holdout-lock"
    create_prediction_lock(
        output_dir=holdout,
        stage="holdout",
        run_id="p16-holdout",
        geometry=geometry(2),
        history_rows=HISTORY,
        future_draw_ids=(13, 14),
        selection=SELECTION,
        now=NOW,
        model_predictions=[
            _row(seed, draw, (2 + seed / 10, 5 + seed / 10, 8 + seed / 10))
            for seed in (1, 2, 3)
            for draw in (13, 14)
        ],
    )
    holdout_score = root / "holdout-score"
    score_prediction_lock(
        lock_dir=holdout,
        output_dir=holdout_score,
        actual_rows=HOLDOUT_ACTUALS,
        actual_source_label="holdout fixture",
        actual_observed_at=NOW,
    )
    lock = root / "lock"
    create_prediction_lock(
        output_dir=lock,
        stage="prospective",
        run_id="p16-prospective",
        geometry=geometry(len(futures)),
        history_rows=HISTORY + HOLDOUT_ACTUALS,
        future_draw_ids=futures,
        selection=SELECTION,
        predecessor_score_dir=holdout_score,
        model_predictions=[
            _row(seed, draw, values_by_draw[draw]) for seed in (1, 2, 3) for draw in futures
        ],
    )
    return lock


def _future_actuals(futures: tuple[int, ...]) -> list[dict[str, Any]]:
    return [{"draw_id": d, "n1": 0, "n2": 3, "n3": 6} for d in futures]


def _score(
    root: Path, lock: Path, futures: tuple[int, ...], policy: object, name: str
) -> dict[str, Any]:
    out = root / name
    score_prediction_lock(
        lock_dir=lock,
        output_dir=out,
        actual_rows=_future_actuals(futures),
        actual_source_label="prospective fixture",
        actual_observed_at=NOW,
        drift_policy=policy,
    )
    return verify_scoring_output(out)["report"]


def test_v2_paired_drift_call_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from loto.autogluon_campaign.holdout_prospective import DriftPolicyV2

    root = tmp_path / "c1"
    values = {d: (HIT if d == 15 else MISS) for d in FUTURES_25}
    lock = _prospective_lock(root, FUTURES_25, values)
    calls: list[tuple[list[float], list[float]]] = []

    def spy(
        hits_candidate: Sequence[float], hits_champion: Sequence[float], alpha: float = 0.05
    ) -> str:
        calls.append((list(hits_candidate), list(hits_champion)))
        return "STABLE"

    monkeypatch.setattr(score_module, "paired_drift_state", spy)
    report = _score(root, lock, FUTURES_25, DriftPolicyV2(), "out")
    assert len(calls) == 1
    candidate, baseline = calls[0]
    # draw 15 hits for all 3 seeds x 3 positions, draws 16..39 miss: in draw order
    assert candidate == [1.0] * 9 + [0.0] * 216
    # baseline_median hits every position of every draw, repeated to seed length
    assert baseline == [1.0] * 225
    assert report["drift_state"] == "STABLE"


def test_v2_few_draws_insufficient_data(tmp_path: Path) -> None:
    from loto.autogluon_campaign.holdout_prospective import DriftPolicyV2

    root = tmp_path / "c2"
    futures = (15, 16)  # 2 draws x 3 seeds x 3 positions = 18 paired values < 20
    lock = _prospective_lock(root, futures, {d: MISS for d in futures})
    report = _score(root, lock, futures, DriftPolicyV2(), "out")
    assert report["drift_state"] == "INSUFFICIENT_DATA"
    assert report["operational_state"] == "CONTINUE_SHADOW"


def test_v2_all_miss_is_critical(tmp_path: Path) -> None:
    from loto.autogluon_campaign.holdout_prospective import DriftPolicyV2

    root = tmp_path / "c3a"
    lock = _prospective_lock(root, FUTURES_25, {d: MISS for d in FUTURES_25})
    policy = DriftPolicyV2(baseline_id="baseline_median")
    report = _score(root, lock, FUTURES_25, policy, "out")
    assert report["drift_state"] == "CRITICAL"


def test_v2_equal_hits_stable(tmp_path: Path) -> None:
    from loto.autogluon_campaign.holdout_prospective import DriftPolicyV2

    root = tmp_path / "c3b"
    lock = _prospective_lock(root, FUTURES_25, {d: HIT for d in FUTURES_25})
    report = _score(root, lock, FUTURES_25, DriftPolicyV2(), "out")
    assert report["drift_state"] == "STABLE"


def test_v1_files_byte_identical(tmp_path: Path) -> None:
    root = tmp_path / "c4"
    lock = _prospective_lock(root, FUTURES_25, {d: MISS for d in FUTURES_25})
    first, second = root / "v1-a", root / "v1-b"
    for out in (first, second):
        score_prediction_lock(
            lock_dir=lock,
            output_dir=out,
            actual_rows=_future_actuals(FUTURES_25),
            actual_source_label="prospective fixture",
            actual_observed_at=NOW,
        )
    files_a = {p.name: p.read_bytes() for p in sorted(first.iterdir())}
    files_b = {p.name: p.read_bytes() for p in sorted(second.iterdir())}
    assert files_a == files_b
    assert len(files_a) == 11 and "DRIFT_REPORT.json" in files_a
    # v1 rule by hand: reference hit 1.0, selected mean hit 0.0 (all miss), drop 1.0
    report = json.loads((first / "SCORING_REPORT.json").read_text())
    assert report["drift_state"] == "CRITICAL"
    assert report["operational_state"] == "BLOCK_PROMOTION_RETRAIN_REVIEW_REQUIRED"
    drift = json.loads((first / "DRIFT_REPORT.json").read_text())
    assert drift["hit_at_1_drop"] == pytest.approx(1.0)
