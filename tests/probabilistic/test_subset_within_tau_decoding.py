"""T-5152 (issue 495): subset decoding uses within-tau and records decoder_objective."""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
import pytest

from loto.evaluation.metrics_general import positional_metrics
from loto.evaluation.theory_general import theoretical_bounds
from loto.game.geometry import GameGeometry
from loto.probabilistic.contracts import ProbabilisticRunConfig
from loto.probabilistic.dataset import DatasetBundle
from loto.probabilistic.subset_evaluation import BASELINES, evaluate_cutoff

GEOMETRY = GameGeometry(key="toy-select", family="select", positions=3, value_min=1, value_max=8)
TAU = 1
CUTOFF = 16
SEED = 11


def _symmetric_bundle() -> DatasetBundle:
    """Sixteen training rows in which every candidate is chosen exactly six times."""
    base = [sorted([i, (i + 3) % 8, (i + 6) % 8]) for i in range(8)]
    rows = base + base + [sorted([0, 1, 2])]
    indicator = np.zeros((len(rows), GEOMETRY.universe_size), dtype=np.int8)
    values = np.zeros((len(rows), GEOMETRY.positions), dtype=np.int64)
    for index, row in enumerate(rows):
        indicator[index, row] = 1
        values[index] = np.asarray(row, dtype=int) + GEOMETRY.value_min
    frame = pd.DataFrame(values, columns=GEOMETRY.column_names())
    frame.insert(0, "draw_no", np.arange(1, len(rows) + 1))
    return DatasetBundle(
        game=GEOMETRY.key,
        geometry=GEOMETRY,
        frame=frame,
        values=values,
        draw_ids=tuple(str(index + 1) for index in range(len(rows))),
        data_version="toy-symmetric",
        feature_set_hash="toy-feature-hash",
        candidate_indicator=indicator,
        set_members=tuple(tuple(int(value) for value in row) for row in values),
        set_cardinality=GEOMETRY.positions,
    )


def _config() -> ProbabilisticRunConfig:
    payload: dict[str, object] = {
        "models": ["pp-conditional-bernoulli-fixed-k"],
        "games": ["loto7"],
        "seeds": [SEED],
        "folds": 1,
        "test_size": 1,
        "min_train_size": 10,
        "posterior_draws": 32,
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
    """Mean element_within_1 of ``prediction`` over all C(8, 3) possible actual draws."""
    predicted = np.asarray(prediction, dtype=int)
    rates = [
        positional_metrics(np.asarray(actual, dtype=int), predicted, GEOMETRY, tau=TAU)[
            "element_within_1"
        ]
        for actual in itertools.combinations(range(1, 9), 3)
    ]
    return float(np.mean(rates))


def _baseline_row(baseline_rows: list[dict[str, object]], name: str) -> dict[str, object]:
    matches = [row for row in baseline_rows if row["baseline"] == name]
    assert len(matches) == 1
    return matches[0]


def test_equal_weights_reach_within_tau_ceiling() -> None:
    model_row, _ = evaluate_cutoff(_symmetric_bundle(), _config(), cutoff=CUTOFF, seed=SEED)
    assert model_row.get("decoder_objective") == "within_tau"
    ceiling = theoretical_bounds(GEOMETRY, tau=TAU).within_tau_ceiling
    assert _expected_within_tau_rate(model_row["prediction"]) == pytest.approx(ceiling)


def test_inclusion_only_model_is_labelled_top_k_inclusion() -> None:
    _, baseline_rows = evaluate_cutoff(_symmetric_bundle(), _config(), cutoff=CUTOFF, seed=SEED)
    frequency = _baseline_row(baseline_rows, "frequency")
    assert frequency.get("decoder_objective") == "top_k_inclusion"


def test_best_theoretical_constant_is_always_compared() -> None:
    assert "theoretical_constant" in BASELINES
    _, baseline_rows = evaluate_cutoff(_symmetric_bundle(), _config(), cutoff=CUTOFF, seed=SEED)
    constant = _baseline_row(baseline_rows, "theoretical_constant")
    target = list(theoretical_bounds(GEOMETRY, tau=TAU).tau_prediction)
    assert constant["prediction"] == target
