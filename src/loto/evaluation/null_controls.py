"""Negative controls for point forecasters (spec 013).

A model is evaluated on real, time-shuffled and uniform-random series with one procedure and one
baseline: the ±1-optimal constant forecast. A gain on a control series is not predictability.
A clean result is not proof that no leak exists; it covers only leaks that also act on these series.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

import numpy as np
import pandas as pd

from loto.evaluation.accuracy_v2 import draw_clustered_hit_at_1_scores
from loto.evaluation.metrics_general import (
    expected_calibration_error,
    positional_metrics,
    set_overlap_metrics,
)
from loto.evaluation.multiplicity import holm
from loto.evaluation.null_series import time_shuffled, uniform_random, validate_history
from loto.evaluation.power_analysis import PowerPlan, minimum_detectable_effect
from loto.evaluation.raw_baselines import geometry_for_logical_game
from loto.evaluation.splits import split_development_holdout
from loto.evaluation.theory_general import theoretical_bounds
from loto.game.geometry import GameGeometry

ControlKind = Literal["time_shuffled", "uniform_random"]
ControlStatus = Literal["CLEAN", "TRIPPED", "INCONCLUSIVE"]
Outcome = Literal["REJECTED", "INCONCLUSIVE", "ELIGIBLE_FOR_JUDGE"]

CONTROL_KINDS: tuple[ControlKind, ...] = ("time_shuffled", "uniform_random")
PRIMARY_METRIC = "hit_pm1"
BATCH_ATOL = 1e-3
"""Allowed numeric difference between a batched and a single forecast of the same target."""


@dataclass(frozen=True)
class Forecast:
    """Point forecasts (N, P) and, optionally, a PMF (N, P, V) over the game's values."""

    points: np.ndarray
    pmf: np.ndarray | None = None


Forecaster = Callable[[Sequence[pd.DataFrame]], "np.ndarray | Forecast"]


@dataclass(frozen=True)
class ControlConfig:
    holdout_size: int = 50
    eval_draws: int = 400
    min_train: int = 200
    seeds: tuple[int, ...] = (1, 2, 3)
    alpha: float = 0.05
    n_boot: int = 10_000
    known_leak_fraction: float = 0.10
    eval_draws_by_game: tuple[tuple[str, int], ...] = (("bingo5", 200),)
    """Exceptions to ``eval_draws``. Bingo5 is weekly and too short for 400 evaluation draws."""

    def draws_for(self, game: str) -> int:
        return dict(self.eval_draws_by_game).get(game, self.eval_draws)

    def __post_init__(self) -> None:
        windows = [self.eval_draws, *(draws for _, draws in self.eval_draws_by_game)]
        if self.holdout_size < 0 or min(windows) < 2 or self.min_train < 1 or self.n_boot < 1:
            raise ValueError("holdout_size >= 0, eval_draws >= 2, min_train >= 1, n_boot >= 1")
        if not self.seeds or len(set(self.seeds)) != len(self.seeds):
            raise ValueError("seeds must be non-empty and unique")
        if not 0.0 < self.alpha < 1.0 or not 0.0 < self.known_leak_fraction < 1.0:
            raise ValueError("alpha and known_leak_fraction must be in (0, 1)")
        if round(self.known_leak_fraction * min(windows)) < 1:
            raise ValueError("known_leak_fraction selects no draw")


@dataclass(frozen=True)
class SeriesResult:
    game: str
    series: str
    seed: int | None
    n_draws: int
    metrics: dict[str, float]
    baseline_hit_at_1: float
    median_hit_at_1: float
    gain: float
    p_value: float
    known_leak_p_value: float
    minimum_detectable_effect: float | None
    probabilistic: dict[str, float] | Literal["NOT_PROVIDED"]
    input_sha256: str
    forecast_sha256: str


@dataclass(frozen=True)
class ControlReport:
    model_id: str
    config: ControlConfig
    real: dict[str, SeriesResult]
    controls: tuple[SeriesResult, ...]
    control_adjusted_p: tuple[float, ...]
    known_leak_detected: dict[str, dict[str, bool]]
    """Per game and control kind: was the artificial leak found in at least one seed?"""
    tripped: tuple[str, ...]
    status: dict[str, ControlStatus]
    """Per game. A significant control in any game trips every game: the pipeline is shared."""

    def real_p_values(self) -> dict[tuple[str, str, str], float]:
        """This model's part of the program family, keyed (model, game, metric)."""
        return {(self.model_id, g, PRIMARY_METRIC): r.p_value for g, r in self.real.items()}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _require_resamples(tests: int, alpha: float, n_boot: int) -> None:
    if tests / (n_boot + 1) > alpha:
        raise ValueError(f"n_boot={n_boot} cannot reach alpha={alpha} after Holm over {tests}")


def bootstrap_p_value(differences: np.ndarray, *, n_boot: int, seed: int) -> float:
    """One-sided p-value for a positive mean difference, resampling draws; never 0."""
    values = np.asarray(differences, dtype=float)
    if values.ndim != 1 or values.size < 2 or not np.isfinite(values).all():
        raise ValueError("differences must be one finite score per draw, at least 2 draws")
    mean = values.mean()
    picks = np.random.default_rng(seed).integers(0, values.size, size=(n_boot, values.size))
    centred = values[picks].mean(axis=1) - mean
    exceed = int(np.sum(centred >= mean - 1e-12))
    return (exceed + 1) / (n_boot + 1)


def _forecast(
    forecaster: Forecaster, histories: list[pd.DataFrame], geometry: GameGeometry
) -> Forecast:
    raw = forecaster(histories)
    result = raw if isinstance(raw, Forecast) else Forecast(np.asarray(raw))
    points = np.asarray(result.points, dtype=float)
    expected = (len(histories), geometry.positions)
    if points.shape != expected or not np.isfinite(points).all():
        raise ValueError(f"forecast must be finite with shape {expected}, got {points.shape}")
    if result.pmf is None:
        return Forecast(points)
    pmf = np.asarray(result.pmf, dtype=float)
    if pmf.shape != (*expected, geometry.universe_size) or not np.isfinite(pmf).all():
        raise ValueError(f"pmf must be finite with shape {(*expected, geometry.universe_size)}")
    if np.any(pmf < 0.0) or not np.allclose(pmf.sum(axis=2), 1.0, atol=1e-6):
        raise ValueError("pmf rows must be non-negative and sum to 1")
    return Forecast(points, pmf)


def _walk_forward(
    rows: pd.DataFrame, forecaster: Forecaster, geometry: GameGeometry, eval_draws: int
) -> Forecast:
    start = len(rows) - eval_draws
    batch = _forecast(forecaster, [rows.iloc[:t].copy() for t in range(start, len(rows))], geometry)
    alone = _forecast(forecaster, [rows.iloc[:start].copy()], geometry)
    pairs = [(batch.points[0], alone.points[0])]
    if batch.pmf is not None and alone.pmf is not None:
        pairs.append((batch.pmf[0], alone.pmf[0]))
    if any(not np.allclose(a, b, rtol=0.0, atol=BATCH_ATOL) for a, b in pairs):
        raise ValueError(
            "the first forecast changes when later histories leave the batch: either it uses them "
            "(leak) or the forecaster is not deterministic (fix its seed per target)"
        )
    return batch


def _probabilistic(
    actual: np.ndarray, pmf: np.ndarray | None, geometry: GameGeometry
) -> dict[str, float] | Literal["NOT_PROVIDED"]:
    if pmf is None:
        return "NOT_PROVIDED"
    observed = actual[:, :, None] == np.asarray(geometry.values)[None, None, :]
    return {
        "log_loss": float(-np.mean(np.log(np.clip(pmf[observed], 1e-12, 1.0)))),
        "ece": expected_calibration_error(observed, pmf),
    }


def _metrics(actual: np.ndarray, points: np.ndarray, geometry: GameGeometry) -> dict[str, float]:
    positional = positional_metrics(actual, points, geometry, tau=1)
    metrics = {
        "hit_at_1": positional["element_within_1"],
        "all_positions_hit_at_1": positional["row_within_1"],
        "mae": positional["position_mae"],
        "mse": positional["position_mse"],
        "rmse": positional["position_rmse"],
    }
    overlap = set_overlap_metrics(actual, np.rint(points), geometry)
    if overlap["set_overlap_supported"]:
        metrics["mean_hits"] = overlap[f"mean_hits_at_{geometry.positions}"]
    return metrics


def _sha256(*parts: np.ndarray) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(np.ascontiguousarray(part).tobytes())
    return digest.hexdigest()


def _evaluate_series(
    rows: pd.DataFrame,
    game: str,
    series: str,
    seed: int | None,
    forecaster: Forecaster,
    config: ControlConfig,
    tests: int,
) -> SeriesResult:
    """Score one series. ``tests`` is the family size used for the detectable effect."""
    geometry = geometry_for_logical_game(game)
    bounds = theoretical_bounds(geometry, tau=1)
    values = rows[geometry.column_names()].to_numpy(dtype=np.int64)
    eval_draws = config.draws_for(game)
    actual = values[-eval_draws:]
    forecast = _walk_forward(rows, forecaster, geometry, eval_draws)

    def scores(points: np.ndarray) -> np.ndarray:
        return draw_clustered_hit_at_1_scores(actual, points)

    baseline = scores(np.tile(np.asarray(bounds.tau_prediction, dtype=float), (len(actual), 1)))
    median = scores(np.tile(np.asarray(bounds.median_prediction, dtype=float), (len(actual), 1)))
    difference = scores(forecast.points) - baseline

    label = f"{geometry.key}|{series}|{seed}".encode()
    boot_seed = int.from_bytes(hashlib.sha256(label).digest()[:8], "big")
    leaked = forecast.points.copy()
    count = round(config.known_leak_fraction * len(actual))
    picks = np.random.default_rng(boot_seed).choice(len(actual), size=count, replace=False)
    leaked[picks] = actual[picks]

    spread = float(difference.std(ddof=1))
    plan = PowerPlan(alpha=config.alpha, multiplicity=tests)
    detectable = (
        minimum_detectable_effect(len(actual), spread, plan=plan).minimum_detectable_effect
        if spread > 0.0
        else None
    )
    dates = rows["draw_date"].astype(str).str.cat(sep="|").encode()
    return SeriesResult(
        game=game,
        series=series,
        seed=seed,
        n_draws=len(actual),
        metrics=_metrics(actual, forecast.points, geometry),
        baseline_hit_at_1=float(baseline.mean()),
        median_hit_at_1=float(median.mean()),
        gain=float(difference.mean()),
        p_value=bootstrap_p_value(difference, n_boot=config.n_boot, seed=boot_seed),
        known_leak_p_value=bootstrap_p_value(
            scores(leaked) - baseline, n_boot=config.n_boot, seed=boot_seed
        ),
        minimum_detectable_effect=detectable,
        probabilistic=_probabilistic(actual, forecast.pmf, geometry),
        input_sha256=_sha256(
            rows["draw_no"].to_numpy(dtype=np.int64), np.frombuffer(dates, dtype=np.uint8), values
        ),
        forecast_sha256=_sha256(forecast.points, *([] if forecast.pmf is None else [forecast.pmf])),
    )


def _development_rows(history: pd.DataFrame, game: str, config: ControlConfig) -> pd.DataFrame:
    validate_history(history, game)
    needed = config.holdout_size + config.min_train + config.draws_for(game)
    if len(history) < needed:
        raise ValueError(f"{game}: {len(history)} rows, at least {needed} are required")
    development, _ = split_development_holdout(len(history), config.holdout_size)
    return history.iloc[development].reset_index(drop=True)


def _status(tripped: Sequence[str], leak_found: Mapping[str, bool]) -> ControlStatus:
    if tripped:
        return "TRIPPED"
    return "CLEAN" if all(leak_found.values()) else "INCONCLUSIVE"


def run_controls(
    histories: Mapping[str, pd.DataFrame],
    forecaster_for: Callable[[str], Forecaster],
    model_id: str,
    config: ControlConfig | None = None,
) -> ControlReport:
    """Evaluate one model on real and control series; every input is checked before any forecast."""
    settings = config or ControlConfig()
    if not histories:
        raise ValueError("at least one game is required")
    tests = len(histories) * len(CONTROL_KINDS) * len(settings.seeds)
    _require_resamples(tests, settings.alpha, settings.n_boot)
    development = {g: _development_rows(h, g, settings) for g, h in histories.items()}

    real: dict[str, SeriesResult] = {}
    controls: list[SeriesResult] = []
    for game, rows in development.items():
        forecaster = forecaster_for(game)
        real[game] = _evaluate_series(
            rows, game, "real", None, forecaster, settings, len(histories)
        )
        for kind in CONTROL_KINDS:
            for seed in settings.seeds:
                series = (
                    time_shuffled(rows, seed)
                    if kind == "time_shuffled"
                    else uniform_random(rows, game, seed)
                )
                controls.append(
                    _evaluate_series(series, game, kind, seed, forecaster, settings, tests)
                )

    correction = holm([item.p_value for item in controls], settings.alpha)
    leak = holm([item.known_leak_p_value for item in controls], settings.alpha)
    significant = {c.series for c, flag in zip(controls, correction.rejected, strict=True) if flag}
    tripped = tuple(kind for kind in CONTROL_KINDS if kind in significant)
    found = {(c.game, c.series) for c, flag in zip(controls, leak.rejected, strict=True) if flag}
    detected: dict[str, dict[str, bool]] = {
        g: {kind: (g, kind) in found for kind in CONTROL_KINDS} for g in histories
    }
    return ControlReport(
        model_id=model_id,
        config=settings,
        real=real,
        controls=tuple(controls),
        control_adjusted_p=correction.adjusted_p,
        known_leak_detected=detected,
        tripped=tripped,
        status={game: _status(tripped, detected[game]) for game in histories},
    )


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    reason: str | None
    real_adjusted_p: float


def decide(
    report: ControlReport,
    real_family_p: Mapping[tuple[str, str, str], float],
    alpha: float | None = None,
) -> dict[str, Decision]:
    """Decide per game. ``real_family_p`` must hold every real-data test of the research cycle.

    The outcome is never an acceptance: ``ELIGIBLE_FOR_JUDGE`` only allows the independent Judge
    to look at the model.
    """
    level = report.config.alpha if alpha is None else alpha
    for key, p_value in report.real_p_values().items():
        if key not in real_family_p or abs(real_family_p[key] - p_value) > 1e-12:
            raise ValueError(f"the program family lacks {key} or holds a different p-value")
    _require_resamples(len(real_family_p), level, report.config.n_boot)
    adjusted = dict(
        zip(real_family_p, holm(list(real_family_p.values()), level).adjusted_p, strict=True)
    )
    decisions: dict[str, Decision] = {}
    for game in report.real:
        p_value = adjusted[(report.model_id, game, PRIMARY_METRIC)]
        outcome: Outcome = "REJECTED"
        reason: str | None
        if "uniform_random" in report.tripped:
            reason = "UNIFORM_GAIN"
        elif "time_shuffled" in report.tripped:
            reason = "SHUFFLE_GAIN"
        elif p_value > level:
            reason = "NO_REAL_GAIN"
        elif report.status[game] != "CLEAN":
            outcome, reason = "INCONCLUSIVE", "KNOWN_LEAK_MISSED"
        else:
            outcome, reason = "ELIGIBLE_FOR_JUDGE", None
        decisions[game] = Decision(outcome, reason, p_value)
    return decisions
