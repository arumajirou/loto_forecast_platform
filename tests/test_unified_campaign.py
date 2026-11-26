from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from loto.evaluation.metric_registry import REQUIRED_BASELINE_IDS, REQUIRED_POINT_METRICS
from loto.evaluation.unified_campaign import (
    UnifiedCampaignConfig,
    _decode_candidate_probability_matrix,
    build_campaign_plan,
    run_unified_campaign,
)
from loto.game.geometry import geometry_for, known_games
from loto.models.catalog_full import build_catalog


def _synthetic(game: str, *, rows: int = 32, seed: int = 7) -> pd.DataFrame:
    geometry = geometry_for(game)
    rng = np.random.default_rng(seed)
    payload = []
    for draw in range(rows):
        universe = np.arange(geometry.value_min, geometry.value_max + 1)
        if geometry.family == "select":
            values = np.sort(rng.choice(universe, size=geometry.positions, replace=False))
        else:
            values = rng.choice(universe, size=geometry.positions, replace=True)
        payload.append(
            {
                "draw_no": draw + 1,
                **dict(zip(geometry.column_names(), values.tolist(), strict=True)),
            }
        )
    return pd.DataFrame(payload)


def _config(tmp_path: Path, **updates) -> UnifiedCampaignConfig:
    base = {
        "output_dir": tmp_path / "campaign",
        "git_commit": "1" * 40,
        "seeds": (1, 2),
        "folds": 1,
        "test_size": 2,
        "min_train_size": 12,
        "holdout_size": 4,
        "max_trials": 1,
        "parallel_trials": 1,
        "max_steps": 1,
        "device": "cpu",
    }
    base.update(updates)
    return UnifiedCampaignConfig(**base)


def test_plan_materialises_every_requested_catalog_game_pair(tmp_path: Path) -> None:
    config = _config(tmp_path, seeds=(1,), holdout_size=0)
    plan = build_campaign_plan(config)
    assert len(plan) == len(build_catalog()) * len(known_games())
    assert len({(row["game"], row["candidate_id"]) for row in plan}) == len(plan)


@pytest.mark.parametrize("game", known_games())
def test_baseline_only_campaign_runs_every_required_metric_and_seal(
    tmp_path: Path, game: str
) -> None:
    output = tmp_path / game
    config = _config(
        tmp_path,
        output_dir=output,
        games=(game,),
        model_ids=(),
    )
    summary = run_unified_campaign({game: _synthetic(game)}, config)
    assert summary["matrix_complete"] is True
    assert summary["expected_model_game_pairs"] == 0
    assert summary["holdout_evaluated"] is False
    assert summary["prospective_evaluated"] is False
    baselines = [row for row in summary["results"] if row["source"] == "baseline"]
    assert {row["candidate_id"] for row in baselines} == {
        f"baseline:{name}" for name in REQUIRED_BASELINE_IDS
    }
    assert all(row["status"] == "SUCCEEDED" for row in baselines)
    for row in baselines:
        assert set(row["seed_summary"]) == set(REQUIRED_POINT_METRICS)
        for seed_result in row["seed_results"]:
            lock = Path(seed_result["prediction_lock"]["path"])
            payload = json.loads(lock.read_text(encoding="utf-8"))
            assert payload["actuals_known"] is False
            assert payload["predictions"]
            metadata = seed_result["runtime_samples"][0]["metadata"]
            assert metadata["decoder_id"].startswith("baseline-")
            assert metadata["distribution_source"] == "baseline_native"
    assert (output / "SHA256SUMS").is_file()


def test_probability_matrix_routing_uses_family_specific_within_tau_decoders() -> None:
    digit_geometry = geometry_for("numbers3")
    digit_row = np.asarray([0.01, 0.01, 0.01, 0.24, 0.20, 0.23, 0.01, 0.01, 0.01, 0.27])
    digit_matrix = np.vstack([digit_row, digit_row, digit_row])
    digit_prediction, digit_metadata = _decode_candidate_probability_matrix(
        digit_matrix,
        digit_geometry,
        tau=1,
        target_mode="exact_match",
    )
    assert digit_prediction.tolist() == [4, 4, 4]
    assert digit_metadata == {
        "distribution_source": "slot_binary_candidate_probabilities",
        "distribution_adapter_id": "row-normalized-slot-binary-probability-v1",
        "decoder_id": "within-tau-independent-slot-v1",
        "decoder_objective": "within_tau",
        "tau": 1,
        "target_mode": "exact_match",
        "distribution_semantics": "exact_digit_pmf",
    }

    select_geometry = geometry_for("mini")
    select_matrix = np.ones((select_geometry.positions, select_geometry.universe_size), dtype=float)
    select_prediction, select_metadata = _decode_candidate_probability_matrix(
        select_matrix,
        select_geometry,
        tau=1,
        target_mode="exact_match",
    )
    select_geometry.validate_outcome(select_prediction.tolist())
    assert select_metadata["decoder_id"] == "within-tau-constrained-dp-v1"
    assert select_metadata["distribution_adapter_id"] == "row-normalized-slot-binary-probability-v1"
    assert select_metadata["decoder_objective"] == "within_tau"
    assert select_metadata["target_mode"] == "exact_match"
    assert select_metadata["distribution_semantics"] == "exact_digit_pmf"


def test_probability_matrix_routing_uses_direct_utility_for_within_tau_target_mode() -> None:
    """target_mode='within_tau' must decode the surface directly (no re-convolution): construct a
    q where argmax(q) != argmax(convolve(q)) and confirm the direct-utility path selects
    argmax(q), not the convolved optimum."""
    digit_geometry = geometry_for("numbers3")
    # An isolated single peak at value 0 (argmax(q)=0) is beaten under a tau=1 window by the
    # cluster of three adjacent, individually-smaller values at 4/5/6 (argmax(convolve(q))=5).
    row = np.asarray([0.50, 0.00, 0.00, 0.00, 0.30, 0.30, 0.30, 0.00, 0.00, 0.00])
    digit_matrix = np.vstack([row, row, row])

    convolved_prediction, _ = _decode_candidate_probability_matrix(
        digit_matrix,
        digit_geometry,
        tau=1,
        target_mode="exact_match",
    )
    assert convolved_prediction.tolist() == [5, 5, 5]

    direct_prediction, direct_metadata = _decode_candidate_probability_matrix(
        digit_matrix,
        digit_geometry,
        tau=1,
        target_mode="within_tau",
    )
    assert direct_prediction.tolist() == [0, 0, 0]
    assert direct_metadata == {
        "distribution_source": "slot_binary_candidate_probabilities",
        "distribution_adapter_id": "direct-utility-slot-binary-candidate-probability-v1",
        "decoder_id": "direct-utility-independent-slot-v1",
        "decoder_objective": "direct_within_tau_utility",
        "tau": 1,
        "target_mode": "within_tau",
        "distribution_semantics": "direct_within_tau_utility_probability",
    }

    select_geometry = geometry_for("mini")
    select_matrix = np.full(
        (select_geometry.positions, select_geometry.universe_size), 0.4, dtype=float
    )
    select_prediction, select_metadata = _decode_candidate_probability_matrix(
        select_matrix,
        select_geometry,
        tau=1,
        target_mode="within_tau",
    )
    select_geometry.validate_outcome(select_prediction.tolist())
    assert select_metadata["decoder_id"] == "direct-utility-constrained-dp-v1"
    assert select_metadata["decoder_objective"] == "direct_within_tau_utility"
    assert select_metadata["target_mode"] == "within_tau"
    assert select_metadata["distribution_semantics"] == "direct_within_tau_utility_probability"


def test_decode_candidate_probability_matrix_rejects_unknown_target_mode() -> None:
    geometry = geometry_for("numbers3")
    matrix = np.full((geometry.positions, geometry.universe_size), 0.5, dtype=float)
    with pytest.raises(ValueError, match="unknown target_mode"):
        _decode_candidate_probability_matrix(matrix, geometry, tau=1, target_mode="bogus")


def test_candidate_bridge_executes_logistic_for_digit_and_select_games(tmp_path: Path) -> None:
    games = ("numbers3", "loto7")
    config = _config(
        tmp_path,
        games=games,
        model_ids=("logistic",),
        seeds=(1,),
    )
    summary = run_unified_campaign({game: _synthetic(game) for game in games}, config)
    rows = [row for row in summary["results"] if row["source"] == "catalog"]
    assert len(rows) == 2
    assert all(row["status"] == "SUCCEEDED" for row in rows)
    assert all(row["seed_summary"]["hit_at_1"]["count"] == 1 for row in rows)

    by_game = {row["game"]: row for row in rows}
    digit_metadata = by_game["numbers3"]["seed_results"][0]["runtime_samples"][0]["metadata"]
    select_metadata = by_game["loto7"]["seed_results"][0]["runtime_samples"][0]["metadata"]
    assert digit_metadata["decoder_id"] == "within-tau-independent-slot-v1"
    assert select_metadata["decoder_id"] == "within-tau-constrained-dp-v1"
    for metadata in (digit_metadata, select_metadata):
        assert metadata["distribution_source"] == "slot_binary_candidate_probabilities"
        assert metadata["distribution_adapter_id"] == "row-normalized-slot-binary-probability-v1"
        assert metadata["decoder_objective"] == "within_tau"
        assert metadata["tau"] == 1


@pytest.mark.parametrize("model_id", ["logistic", "isotonic-calibrated-logistic"])
def test_target_mode_comparability_across_estimators(tmp_path: Path, model_id: str) -> None:
    """exact_match and within_tau must run to completion under identical fold/seed/feature
    conditions for the same estimator, producing the same required-metric structure."""
    rows_by_mode: dict[str, dict] = {}
    for target_mode in ("exact_match", "within_tau"):
        config = _config(
            tmp_path,
            output_dir=tmp_path / f"{model_id}-{target_mode}",
            games=("numbers4",),
            model_ids=(model_id,),
            seeds=(1, 2),
            target_mode=target_mode,
        )
        summary = run_unified_campaign({"numbers4": _synthetic("numbers4")}, config)
        row = next(item for item in summary["results"] if item["source"] == "catalog")
        assert row["status"] == "SUCCEEDED", row.get("reason")
        rows_by_mode[target_mode] = row

    exact_row = rows_by_mode["exact_match"]
    tau_row = rows_by_mode["within_tau"]
    assert (
        set(exact_row["seed_summary"])
        == set(tau_row["seed_summary"])
        == set(REQUIRED_POINT_METRICS)
    )
    for row in (exact_row, tau_row):
        assert len(row["seed_results"]) == 2
        for seed_result in row["seed_results"]:
            assert set(seed_result["fold_metrics"]) == {"fold-01"}
            assert set(seed_result["worst_fold"]) == set(REQUIRED_POINT_METRICS)
            for metric_id in REQUIRED_POINT_METRICS:
                assert seed_result["worst_fold"][metric_id]["fold_id"] == "fold-01"


def test_numbers4_accuracy_v2_retains_position_utility_and_paired_draw_evidence(
    tmp_path: Path,
) -> None:
    output = tmp_path / "numbers4-accuracy-v2"
    config = _config(
        tmp_path,
        output_dir=output,
        games=("numbers4",),
        model_ids=("logistic",),
        seeds=(1, 2),
        target_mode="within_tau",
        comparison_arms=("baseline:mean", "baseline:median", "logistic"),
    )
    summary = run_unified_campaign({"numbers4": _synthetic("numbers4")}, config)
    logistic = next(
        item
        for item in summary["results"]
        if item["candidate_id"] == "logistic" and item["status"] == "SUCCEEDED"
    )
    expected_position_metrics = {
        "position_1_hit_at_1",
        "position_2_hit_at_1",
        "position_3_hit_at_1",
        "position_4_hit_at_1",
    }
    for seed_result in logistic["seed_results"]:
        assert expected_position_metrics <= set(seed_result["metrics"])
        assert expected_position_metrics <= set(seed_result["fold_metrics"]["fold-01"])
        assert seed_result["utility_calibration_diagnostics"]["applicable"] is True
        assert seed_result["utility_calibration_diagnostics"]["primary_promotion_metric"] is False
        lock = json.loads(Path(seed_result["prediction_lock"]["path"]).read_text(encoding="utf-8"))
        assert lock["actuals_known"] is False
        assert np.asarray(lock["predictions"][0]["direct_utility_surface"]).shape == (4, 10)

    position_diagnostics = logistic["position_diagnostics"]
    assert set(position_diagnostics["position_metrics"]) == expected_position_metrics
    assert len(position_diagnostics["by_seed"]) == 2
    assert len(position_diagnostics["by_seed_and_fold"]) == 2
    assert position_diagnostics["heterogeneity_policy"]["positions_assumed_different"] is False
    assert (
        position_diagnostics["heterogeneity_policy"]["new_experiment_gate"][
            "requires_reproduced_heterogeneity"
        ]
        is True
    )

    utility = logistic["utility_calibration_diagnostics"]
    assert utility["applicable"] is True
    assert utility["diagnostic_only"] is True
    assert utility["probabilities_must_sum_to_one"] is False
    assert utility["binary_utility_brier_score"]["count"] == 2

    paired = json.loads((output / "PAIRED_DRAW_STATISTICS.json").read_text(encoding="utf-8"))
    assert paired["status"] == "RETAINED"
    comparisons = paired["games"]["numbers4"]["comparisons"]
    assert set(comparisons) == {"B-A", "C-A", "C-B"}
    assert all(item["bootstrap_unit"] == "DRAW" for item in comparisons.values())
    assert all(item["positions_kept_together"] == 4 for item in comparisons.values())
    assert all(item["repetitions"] == 10_000 for item in comparisons.values())

    protocol = json.loads((output / "protocols" / "numbers4.json").read_text(encoding="utf-8"))
    assert protocol["protocol"]["bootstrap_repetitions"] == 10_000
    assert protocol["protocol"]["bootstrap_method"] == (
        "paired_draw_clustered_hit_at_1_ci95_seed20260814"
    )

    promotion = json.loads((output / "DEVELOPMENT_PROMOTION.json").read_text(encoding="utf-8"))
    assert promotion["automatic_promotion"] is False
    assert set(promotion["games"]["numbers4"]["decisions"]) == {"B-A", "C-A", "C-B"}
    assert (output / "FEATURE_IDENTITIES.json").is_file()
    assert (output / "POSITION_DIAGNOSTICS.json").is_file()
    assert (output / "HISTORICAL_PRIOR_POLICY.json").is_file()


def test_historical_prior_archive_is_rejected_before_a_campaign_output_is_created(
    tmp_path: Path,
) -> None:
    from loto.evaluation.accuracy_v2 import HISTORICAL_ARCHIVE_ID

    output = tmp_path / "blocked-historical-prior"
    config = _config(
        tmp_path,
        output_dir=output,
        games=("numbers4",),
        model_ids=(),
        seeds=(1,),
        development_evidence_source_ids=(HISTORICAL_ARCHIVE_ID,),
    )
    with pytest.raises(ValueError, match="hypothesis-generation evidence only"):
        run_unified_campaign({"numbers4": _synthetic("numbers4")}, config)
    assert not output.exists()


def test_feature_subset_selection_is_blocked_until_inner_oof_exists(tmp_path: Path) -> None:
    output = tmp_path / "blocked-feature-selection"
    config = _config(
        tmp_path,
        output_dir=output,
        games=("numbers4",),
        model_ids=(),
        seeds=(1,),
        feature_selection_scope="inner_train_oof_only",
    )
    with pytest.raises(NotImplementedError, match="inside inner Train OOF"):
        run_unified_campaign({"numbers4": _synthetic("numbers4")}, config)
    assert not output.exists()


def test_non_standalone_reconciliation_is_retained_in_matrix(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        games=("loto7",),
        model_ids=("hf-bottomup",),
        seeds=(1,),
    )
    summary = run_unified_campaign({"loto7": _synthetic("loto7")}, config)
    row = next(row for row in summary["results"] if row["source"] == "catalog")
    assert row["status"] == "NON_STANDALONE_METHOD"
    assert summary["matrix_complete"] is True
    assert summary["observed_model_game_pairs"] == 1


def test_loto3_campaign_plan_only_is_wired(capsys: pytest.CaptureFixture[str]) -> None:
    from loto.cli_v3 import build_parser

    args = build_parser().parse_args(
        [
            "campaign",
            "--output",
            "unused",
            "--games",
            "numbers3",
            "--models",
            "logistic",
            "--seeds",
            "1",
            "--git-commit",
            "1" * 40,
            "--plan-only",
        ]
    )
    assert args.func(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "PLANNED"
    assert payload["model_game_pairs"] == 1
    assert payload["plan"][0]["candidate_id"] == "logistic"


def test_output_directory_is_immutable(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        games=("numbers3",),
        model_ids=(),
        seeds=(1,),
    )
    frames = {"numbers3": _synthetic("numbers3")}
    run_unified_campaign(frames, config)
    with pytest.raises(FileExistsError, match="refusing to reuse"):
        run_unified_campaign(frames, config)
