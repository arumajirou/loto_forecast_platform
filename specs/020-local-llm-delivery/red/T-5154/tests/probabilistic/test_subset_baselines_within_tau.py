"""T-5154 (issue 495): frequency baselines and the next draw decode with within-tau."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from loto.evaluation.metrics_general import positional_metrics
from loto.evaluation.theory_general import theoretical_bounds
from loto.game.geometry import GameGeometry
from loto.probabilistic.contracts import ProbabilisticRunConfig
from loto.probabilistic.dataset import DatasetBundle
from loto.probabilistic.subset_evaluation import (
    evaluate_conditional_bernoulli,
    evaluate_cutoff,
)

TOY = GameGeometry(key="toy-select", family="select", positions=3, value_min=1, value_max=8)
MINI = GameGeometry(key="mini", family="select", positions=5, value_min=1, value_max=31)
TAU = 1
SEED = 11


def _bundle(geometry: GameGeometry, rows: list[list[int]]) -> DatasetBundle:
    values = np.asarray(rows, dtype=np.int64)
    indicator = np.zeros((len(rows), geometry.universe_size), dtype=np.int8)
    for index, row in enumerate(rows):
        indicator[index, [value - geometry.value_min for value in row]] = 1
    frame = pd.DataFrame(values, columns=geometry.column_names())
    frame.insert(0, "draw_no", np.arange(1, len(rows) + 1))
    return DatasetBundle(
        game=geometry.key,
        geometry=geometry,
        frame=frame,
        values=values,
        draw_ids=tuple(str(index + 1) for index in range(len(rows))),
        data_version="toy-symmetric",
        feature_set_hash="toy-feature-hash",
        candidate_indicator=indicator,
        set_members=tuple(tuple(int(value) for value in row) for row in rows),
        set_cardinality=geometry.positions,
    )


def _mini_bundle() -> DatasetBundle:
    """Thirty-one training rows with every number chosen exactly five times, and one later draw."""
    rows = [sorted((start + offset) % 31 + 1 for offset in range(5)) for start in range(31)]
    return _bundle(MINI, [*rows, [1, 2, 3, 4, 5]])


def _toy_bundle() -> DatasetBundle:
    """Sixteen rows in which every number is chosen exactly six times."""
    base = [sorted([i, (i + 3) % 8, (i + 6) % 8]) for i in range(8)]
    zero_based = base + base
    return _bundle(TOY, [[value + TOY.value_min for value in row] for row in zero_based])


def _config() -> ProbabilisticRunConfig:
    payload: dict[str, Any] = {
        "models": ["pp-conditional-bernoulli-fixed-k"],
        "games": ["mini"],
        "seeds": [SEED],
        "folds": 1,
        "test_size": 1,
        "min_train_size": 10,
        "posterior_draws": 2000,
        "native_draws": 32,
        "native_max_train_rows": 100,
        "subset_prior_scale": 4.0,
        "subset_max_iter": 500,
        "subset_require_convergence": False,
        "subset_research_gain_min": 1.0,
        "subset_ece_bins": 8,
    }
    return ProbabilisticRunConfig.model_validate(payload)


def _expected_within_tau_rate(prediction: list[int]) -> float:
    """Mean element_within_1 of ``prediction`` over all C(8, 3) equally likely draws."""
    predicted = np.asarray(prediction, dtype=int)
    rates = [
        positional_metrics(np.asarray(actual, dtype=int), predicted, TOY, tau=TAU)[
            "element_within_1"
        ]
        for actual in itertools.combinations(range(1, 9), 3)
    ]
    return float(np.mean(rates))


def _baseline_row(baseline_rows: list[dict[str, Any]], name: str) -> dict[str, Any]:
    matches = [row for row in baseline_rows if row["baseline"] == name]
    assert len(matches) == 1
    return matches[0]


def test_equal_weight_frequency_predicts_the_tau_constant() -> None:
    bundle = _mini_bundle()
    assert bundle.candidate_indicator is not None
    assert set(bundle.candidate_indicator[:31].sum(axis=0).tolist()) == {5}
    _, baseline_rows = evaluate_cutoff(bundle, _config(), cutoff=31, seed=SEED)
    frequency = _baseline_row(baseline_rows, "frequency")
    target = list(theoretical_bounds(MINI, tau=TAU).tau_prediction)
    assert target == [2, 8, 16, 24, 30]
    assert frequency["prediction"] == target


def test_frequency_and_shrinkage_label_within_tau() -> None:
    _, baseline_rows = evaluate_cutoff(_toy_bundle(), _config(), cutoff=15, seed=SEED)
    frequency = _baseline_row(baseline_rows, "frequency")
    shrinkage = _baseline_row(baseline_rows, "statistical_shrinkage")
    assert frequency["decoder_objective"] == "within_tau"
    assert shrinkage["decoder_objective"] == "within_tau"


def test_next_draw_prediction_reaches_the_within_tau_ceiling(tmp_path: Path) -> None:
    bundle = _toy_bundle()
    assert bundle.candidate_indicator is not None
    assert set(bundle.candidate_indicator.sum(axis=0).tolist()) == {6}
    result = evaluate_conditional_bernoulli(
        bundle,
        _config(),
        output_dir=tmp_path,
        fixed_at="2026-08-03T12:00:00+00:00",
    )
    payload = result.prospective_prediction["payload"]
    # 4 and 5 are equally good for the middle number, so the rate is checked, not one prediction.
    ceiling = theoretical_bounds(TOY, tau=TAU).within_tau_ceiling
    assert _expected_within_tau_rate(payload["prediction"]) == pytest.approx(ceiling)
    assert payload["decoder_objective"] == "within_tau"
