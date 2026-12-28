"""RED tests for spec 013 (negative controls). Synthetic data only."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Sequence

import numpy as np
import pandas as pd
import pytest

from loto.combinatorics.estimate import uniform_outcomes
from loto.evaluation.null_controls import (
    ControlConfig,
    ControlReport,
    Forecast,
    bootstrap_p_value,
    decide,
    run_controls,
)
from loto.evaluation.null_series import time_shuffled, uniform_random
from loto.evaluation.theory_general import theoretical_bounds
from loto.game.geometry import geometry_for, known_games

INDEX = ["draw_no", "draw_date"]
SMALL = ControlConfig(holdout_size=10, eval_draws=40, min_train=20, seeds=(1, 2), n_boot=2000)


def make_history(game: str, rows: int = 80, seed: int = 7) -> pd.DataFrame:
    frame = pd.DataFrame(
        uniform_outcomes(game, n_samples=rows, seed=seed),
        columns=geometry_for(game).column_names(),
    )
    frame.insert(0, "draw_date", pd.date_range("2020-01-01", periods=rows, freq="D"))
    frame.insert(0, "draw_no", np.arange(1, rows + 1))
    return frame


class Recorder:
    """Constant forecaster that remembers every history it was given."""

    def __init__(self, values: Sequence[float]) -> None:
        self.values = np.asarray(values, dtype=float)
        self.calls: list[list[pd.DataFrame]] = []

    def __call__(self, histories: Sequence[pd.DataFrame]) -> np.ndarray:
        self.calls.append(list(histories))
        return np.tile(self.values, (len(histories), 1))


def constant_for(game: str) -> Recorder:
    return Recorder(theoretical_bounds(game).tau_prediction)


def run(games: Sequence[str] = ("numbers3",), config: ControlConfig = SMALL) -> ControlReport:
    return run_controls({g: make_history(g) for g in games}, constant_for, "m", config)


# --- generators ---------------------------------------------------------------------


def test_time_shuffled_permutes_whole_draws() -> None:
    history = make_history("mini")
    before = history.copy(deep=True)
    shuffled = time_shuffled(history, seed=3)
    columns = geometry_for("mini").column_names()
    pd.testing.assert_frame_equal(history, before)
    pd.testing.assert_frame_equal(shuffled[INDEX], history[INDEX])
    assert list(shuffled.columns) == list(history.columns)
    assert not shuffled[columns].equals(history[columns])
    assert sorted(map(tuple, shuffled[columns].to_numpy())) == sorted(
        map(tuple, history[columns].to_numpy())
    )


@pytest.mark.parametrize("game", known_games())
def test_uniform_random_is_legal_for_every_game(game: str) -> None:
    history = make_history(game)
    control = uniform_random(history, game, seed=3)
    geometry = geometry_for(game)
    pd.testing.assert_frame_equal(control[INDEX], history[INDEX])
    assert list(control.columns) == list(history.columns)
    assert len(control) == len(history)
    for row in control[geometry.column_names()].to_numpy().tolist():
        geometry.validate_outcome(row)
    assert not control.equals(history)


def test_generators_are_deterministic() -> None:
    history = make_history("numbers4")
    pd.testing.assert_frame_equal(time_shuffled(history, 5), time_shuffled(history, 5))
    pd.testing.assert_frame_equal(
        uniform_random(history, "numbers4", 5), uniform_random(history, "numbers4", 5)
    )
    assert not time_shuffled(history, 5).equals(time_shuffled(history, 6))
    assert not uniform_random(history, "numbers4", 5).equals(uniform_random(history, "numbers4", 6))


def _broken(kind: str) -> pd.DataFrame:
    history = make_history("mini")
    if kind == "missing_position":
        return history.drop(columns="n5")
    if kind == "missing_date":
        return history.drop(columns="draw_date")
    if kind == "bonus":
        return history.assign(bonus1=1)
    if kind == "exogenous":
        return history.assign(temperature=20.0)
    if kind == "nan":
        history["n1"] = history["n1"].astype(float)
        history.loc[4, "n1"] = np.nan
    if kind == "illegal":
        history.loc[4, "n5"] = 99
    if kind == "fraction":
        history["n1"] = history["n1"].astype(float)
        history.loc[4, "n1"] = 1.5
    if kind == "order":
        history.loc[4, "draw_no"] = history.loc[3, "draw_no"]
    return history


@pytest.mark.parametrize(
    "kind",
    [
        "missing_position",
        "missing_date",
        "bonus",
        "exogenous",
        "nan",
        "illegal",
        "fraction",
        "order",
    ],
)
def test_invalid_history_rejected(kind: str) -> None:
    history = _broken(kind)
    recorder = constant_for("mini")
    with pytest.raises(ValueError):
        uniform_random(history, "mini", 1)
    with pytest.raises(ValueError):
        run_controls({"mini": history}, lambda _: recorder, "m", SMALL)
    assert recorder.calls == []
    if kind in {"bonus", "exogenous", "missing_date", "nan", "order"}:
        with pytest.raises(ValueError):
            time_shuffled(history, 1)


# --- harness ------------------------------------------------------------------------


def test_holdout_rows_never_reach_model_or_controls() -> None:
    history = make_history("numbers3")
    columns = geometry_for("numbers3").column_names()
    history[columns] = history[columns] % 5
    history.loc[history.index[-10:], columns] = 9  # marker: only holdout rows contain 9
    recorder = constant_for("numbers3")
    report = run_controls({"numbers3": history}, lambda _: recorder, "m", SMALL)
    assert report.config.holdout_size == 10
    for number, call in enumerate(recorder.calls):
        for seen in call:
            assert seen["draw_no"].max() <= 69
        if number < 6:  # real and shuffled series: two calls each (batch and first target alone)
            assert max(seen[columns].to_numpy().max() for seen in call) <= 4


def test_same_procedure_and_only_past_rows() -> None:
    history = make_history("numbers3")
    recorder = constant_for("numbers3")
    run_controls({"numbers3": history}, lambda _: recorder, "m", SMALL)
    development = history.iloc[:70]
    expected = [development]
    expected += [time_shuffled(development, seed) for seed in SMALL.seeds]
    expected += [uniform_random(development, "numbers3", seed) for seed in SMALL.seeds]
    batches = [call for call in recorder.calls if len(call) > 1]
    assert len(batches) == len(expected)
    for batch, series in zip(batches, expected, strict=True):
        assert [len(item) for item in batch] == list(range(30, 70))
        for item in batch:
            pd.testing.assert_frame_equal(item, series.iloc[: len(item)])


def test_batch_leak_detected() -> None:
    def leaky(histories: Sequence[pd.DataFrame]) -> np.ndarray:
        longest = histories[-1][["d1", "d2", "d3"]].to_numpy(dtype=float)
        return np.tile(longest.mean(axis=0), (len(histories), 1))

    with pytest.raises(ValueError, match="batch"):
        run_controls({"numbers3": make_history("numbers3")}, lambda _: leaky, "m", SMALL)

    def leaky_pmf(histories: Sequence[pd.DataFrame]) -> Forecast:
        last = int(histories[-1]["d1"].iloc[-1])
        pmf = np.zeros((len(histories), 3, 10))
        pmf[:, :, last] = 1.0
        return Forecast(points=np.full((len(histories), 3), 4.0), pmf=pmf)

    with pytest.raises(ValueError, match="batch"):
        run_controls({"numbers3": make_history("numbers3")}, lambda _: leaky_pmf, "m", SMALL)


def test_random_forecaster_error_names_both_causes() -> None:
    rng = np.random.default_rng(0)

    def noisy(histories: Sequence[pd.DataFrame]) -> np.ndarray:
        return rng.normal(5.0, 1.0, size=(len(histories), 3))

    with pytest.raises(ValueError, match="batch.*not deterministic"):
        run_controls({"numbers3": make_history("numbers3")}, lambda _: noisy, "m", SMALL)


@pytest.mark.parametrize("bad", ["shape", "nan"])
def test_invalid_forecast_is_an_error(bad: str) -> None:
    def broken(histories: Sequence[pd.DataFrame]) -> np.ndarray:
        if bad == "shape":
            return np.zeros((len(histories), 2))
        return np.full((len(histories), 3), np.nan)

    with pytest.raises(ValueError, match="forecast"):
        run_controls({"numbers3": make_history("numbers3")}, lambda _: broken, "m", SMALL)


def test_baseline_is_tau_optimal_constant() -> None:
    report = run(("mini",))
    bounds = theoretical_bounds("mini")
    actual = make_history("mini").iloc[30:70][geometry_for("mini").column_names()].to_numpy()
    result = report.real["mini"]
    tau_rate = float(np.mean(np.abs(actual - np.array(bounds.tau_prediction)) <= 1))
    median_rate = float(np.mean(np.abs(actual - np.array(bounds.median_prediction)) <= 1))
    assert result.baseline_hit_at_1 == pytest.approx(tau_rate)
    assert result.median_hit_at_1 == pytest.approx(median_rate)
    assert result.gain == 0.0
    assert result.p_value == 1.0


def test_p_value_is_draw_level_and_never_zero() -> None:
    assert bootstrap_p_value(np.full(50, 0.5), n_boot=999, seed=1) == pytest.approx(1 / 1000)
    assert bootstrap_p_value(np.zeros(50), n_boot=999, seed=1) == 1.0
    assert bootstrap_p_value(np.full(50, -0.5), n_boot=999, seed=1) == 1.0
    noise = np.random.default_rng(0).normal(0.1, 1.0, size=50)
    p_value = bootstrap_p_value(noise, n_boot=999, seed=1)
    assert p_value * 1000 == pytest.approx(round(p_value * 1000))
    with pytest.raises(ValueError):  # positions must be averaged per draw before the test
        bootstrap_p_value(np.zeros((50, 3)), n_boot=999, seed=1)


def test_too_few_resamples_rejected() -> None:
    config = dataclasses.replace(SMALL, n_boot=50)
    recorder = constant_for("numbers3")
    with pytest.raises(ValueError, match="n_boot"):
        run_controls({"numbers3": make_history("numbers3")}, lambda _: recorder, "m", config)
    assert recorder.calls == []
    report = run()
    family = {**report.real_p_values(), **{("other", "g", str(i)): 1.0 for i in range(200)}}
    with pytest.raises(ValueError, match="n_boot"):
        decide(report, family)


def test_default_seeds_and_window() -> None:
    config = ControlConfig()
    assert (config.holdout_size, config.eval_draws, config.seeds) == (50, 400, (1, 2, 3))
    assert {game: config.draws_for(game) for game in known_games()} == {
        "bingo5": 200,
        "loto6": 400,
        "loto7": 400,
        "mini": 400,
        "numbers3": 400,
        "numbers4": 400,
    }
    assert (config.alpha, config.known_leak_fraction) == (0.05, 0.10)
    histories = {"numbers3": make_history("numbers3", 650), "bingo5": make_history("bingo5", 450)}
    report = run_controls(histories, constant_for, "m")
    assert len(report.controls) == 12
    assert {(item.game, item.n_draws) for item in [*report.controls, *report.real.values()]} == {
        ("numbers3", 400),
        ("bingo5", 200),
    }
    with pytest.raises(ValueError, match="numbers3"):
        run_controls({"numbers3": make_history("numbers3", 649)}, constant_for, "m")
    with pytest.raises(ValueError, match="eval_draws"):
        ControlConfig(eval_draws_by_game=(("mini", 1),))


def test_insufficient_rows_rejected() -> None:
    recorder = constant_for("numbers3")
    histories = {"numbers3": make_history("numbers3"), "numbers4": make_history("numbers4", 69)}
    with pytest.raises(ValueError, match="numbers4"):
        run_controls(histories, lambda _: recorder, "m", SMALL)
    assert recorder.calls == []


def test_control_family_is_per_model() -> None:
    report = run(("numbers3", "mini"))
    assert len(report.controls) == 2 * 2 * 2
    assert len(report.control_adjusted_p) == len(report.controls)
    crowded = {**report.real_p_values(), **{("other", "g", str(i)): 1.0 for i in range(50)}}
    alone = decide(report, report.real_p_values())
    assert {d.outcome for d in decide(report, crowded).values()} == {
        d.outcome for d in alone.values()
    }
    assert report.control_adjusted_p == run(("numbers3", "mini")).control_adjusted_p


def test_known_leak_is_detected() -> None:
    history = make_history("numbers3", rows=650)
    report = run_controls({"numbers3": history}, constant_for, "m")
    both = {"time_shuffled": True, "uniform_random": True}
    assert report.known_leak_detected == {"numbers3": both}
    assert report.status == {"numbers3": "CLEAN"}


def test_undetected_leak_is_inconclusive() -> None:
    config = dataclasses.replace(SMALL, known_leak_fraction=0.025)  # one draw of 40
    report = run(config=config)
    assert not any(report.known_leak_detected["numbers3"].values())
    assert report.status == {"numbers3": "INCONCLUSIVE"}


def test_known_leak_is_judged_per_game() -> None:
    """A leak found in one game must not hide that the check failed in another game."""

    def forecaster_for(game: str) -> Recorder:
        return Recorder([31, 31, 1, 1, 1]) if game == "mini" else constant_for(game)

    histories = {g: make_history(g, rows=650) for g in ("mini", "numbers3")}
    report = run_controls(histories, forecaster_for, "m")
    assert report.known_leak_detected == {
        "mini": {"time_shuffled": False, "uniform_random": False},
        "numbers3": {"time_shuffled": True, "uniform_random": True},
    }
    assert report.status == {"mini": "INCONCLUSIVE", "numbers3": "CLEAN"}
    real = {game: dataclasses.replace(r, p_value=0.001) for game, r in report.real.items()}
    report = dataclasses.replace(report, real=real)
    decisions = decide(report, report.real_p_values())
    assert (decisions["mini"].outcome, decisions["mini"].reason) == (
        "INCONCLUSIVE",
        "KNOWN_LEAK_MISSED",
    )
    assert decisions["numbers3"].outcome == "ELIGIBLE_FOR_JUDGE"


# --- decision -----------------------------------------------------------------------


def _edit(report: ControlReport, *, status: str, tripped: tuple[str, ...], p: float):
    real = {game: dataclasses.replace(r, p_value=p) for game, r in report.real.items()}
    statuses = dict.fromkeys(report.real, status)
    return dataclasses.replace(report, status=statuses, tripped=tripped, real=real)


def _decision(status: str, tripped: tuple[str, ...], p: float):
    report = _edit(run(), status=status, tripped=tripped, p=p)
    return decide(report, report.real_p_values())["numbers3"]


@pytest.mark.parametrize(
    ("tripped", "reason"),
    [
        (("uniform_random",), "UNIFORM_GAIN"),
        (("time_shuffled",), "SHUFFLE_GAIN"),
        (("time_shuffled", "uniform_random"), "UNIFORM_GAIN"),
    ],
)
def test_control_gain_rejects(tripped: tuple[str, ...], reason: str) -> None:
    decision = _decision("TRIPPED", tripped, 0.001)
    assert (decision.outcome, decision.reason) == ("REJECTED", reason)


def test_fixed_number_bias_trips_the_shuffled_control() -> None:
    history = make_history("numbers3", rows=650)
    columns = ["d1", "d2", "d3"]
    draws = np.random.default_rng(4).choice(3, size=(650, 3))  # only 0, 1, 2 occur
    history[columns] = draws
    report = run_controls({"numbers3": history}, lambda _: Recorder([1, 1, 1]), "m")
    assert report.tripped == ("time_shuffled",)
    assert decide(report, report.real_p_values())["numbers3"].reason == "SHUFFLE_GAIN"


def test_no_real_gain_rejects() -> None:
    for status in ("CLEAN", "INCONCLUSIVE"):
        decision = _decision(status, (), 0.4)
        assert (decision.outcome, decision.reason) == ("REJECTED", "NO_REAL_GAIN")
    report = _edit(run(), status="CLEAN", tripped=(), p=0.02)
    family = {**report.real_p_values(), ("m", "numbers3", "mae"): 0.9, ("n", "mini", "mae"): 0.9}
    assert decide(report, family)["numbers3"].reason == "NO_REAL_GAIN"  # Holm: 0.02 * 3 > 0.05


def test_decision_table() -> None:
    clean = _decision("CLEAN", (), 0.001)
    assert (clean.outcome, clean.reason) == ("ELIGIBLE_FOR_JUDGE", None)
    unknown = _decision("INCONCLUSIVE", (), 0.001)
    assert (unknown.outcome, unknown.reason) == ("INCONCLUSIVE", "KNOWN_LEAK_MISSED")
    report = run()
    with pytest.raises(ValueError, match="family"):
        decide(report, {("m", "numbers3", "mae"): 0.5})
    with pytest.raises(ValueError, match="family"):
        decide(report, {("m", "numbers3", "hit_pm1"): 0.0001})  # differs from the report


# --- report -------------------------------------------------------------------------


def test_report_fields() -> None:
    report = run(("mini", "numbers3"))
    payload = json.loads(json.dumps(report.to_dict()))
    assert payload["model_id"] == "m"
    assert payload["config"]["holdout_size"] == 10
    for item in [*payload["real"].values(), *payload["controls"]]:
        for key in ("hit_at_1", "mae", "mse", "rmse"):
            assert np.isfinite(item["metrics"][key])
        assert ("mean_hits" in item["metrics"]) == (item["game"] == "mini")
        assert item["probabilistic"] == "NOT_PROVIDED"
        assert item["n_draws"] == 40
        assert len(item["input_sha256"]) == len(item["forecast_sha256"]) == 64
        assert {"median_hit_at_1", "gain", "p_value", "minimum_detectable_effect"} <= set(item)
    assert [c["seed"] for c in payload["controls"]] == [1, 2, 1, 2] * 2
    assert len(payload["control_adjusted_p"]) == len(payload["controls"])

    def with_pmf(histories: Sequence[pd.DataFrame]) -> Forecast:
        n = len(histories)
        return Forecast(points=np.full((n, 3), 4.0), pmf=np.full((n, 3, 10), 0.1))

    scored = run_controls({"numbers3": make_history("numbers3")}, lambda _: with_pmf, "m", SMALL)
    assert scored.real["numbers3"].probabilistic["log_loss"] == pytest.approx(np.log(10))
    assert scored.real["numbers3"].probabilistic["ece"] == pytest.approx(0.0, abs=1e-12)

    def other_pmf(histories: Sequence[pd.DataFrame]) -> Forecast:
        pmf = np.full((len(histories), 3, 10), 0.05)
        pmf[:, :, 0] = 0.55
        return Forecast(points=np.full((len(histories), 3), 4.0), pmf=pmf)

    other = run_controls({"numbers3": make_history("numbers3")}, lambda _: other_pmf, "m", SMALL)
    assert other.real["numbers3"].forecast_sha256 != scored.real["numbers3"].forecast_sha256

    def bad_pmf(histories: Sequence[pd.DataFrame]) -> Forecast:
        n = len(histories)
        return Forecast(points=np.full((n, 3), 4.0), pmf=np.full((n, 3, 10), 0.2))

    with pytest.raises(ValueError, match="pmf"):
        run_controls({"numbers3": make_history("numbers3")}, lambda _: bad_pmf, "m", SMALL)
