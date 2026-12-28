"""T-5041 (issue 484): calibration splits into select (first 60%) and score (last 40%)."""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import loto.kpi_lab.state_machine as state_machine
from loto.kpi_lab.kpi import KpiDefinition
from loto.kpi_lab.state_machine import KpiLab, LabConfig, LabReport, SearchBudget

# Two-sided 95% Student-t critical value for df = 20 - 1 = 19.
T_CRIT = 2.093


class _PassingControls:
    suspend = False
    reason = "controls behaved"

    def to_dict(self) -> dict[str, Any]:
        return {"suspend": False}


def _draws(rows: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 10, size=(rows, 3))


def _run(
    tmp_path: Path,
    name: str,
    draws: np.ndarray,
    monkeypatch: pytest.MonkeyPatch,
    *,
    target_coverage: float = 0.3,
) -> tuple[LabReport, list[dict[str, Any]]]:
    monkeypatch.setattr(state_machine, "run_control_suite", lambda **_: _PassingControls())
    lab = KpiLab(
        LabConfig(
            kpi=KpiDefinition(game="numbers3", n_tickets=60, target_coverage=target_coverage),
            budget=SearchBudget(max_experiments=2, n_monte_carlo=200),
            output_dir=tmp_path / name,
        )
    )
    report = lab.run(draws)
    ledger = lab.output_dir / "ledger.jsonl"
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    return report, rows


def test_chosen_tickets_ignore_score_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # n=200 -> sealed 50, calibration 75, select = int(75*0.6) = 45, so the score
    # slice is rows 75+45 .. 75+75 of the chronological draws.
    base = _draws(200, 7)
    perturbed = base.copy()
    perturbed[120:150] = (perturbed[120:150] + 1) % 10
    report_a, _ = _run(tmp_path, "a", base, monkeypatch)
    report_b, _ = _run(tmp_path, "b", perturbed, monkeypatch)
    params_a = [exp["parameters"] for exp in report_a.experiments]
    params_b = [exp["parameters"] for exp in report_b.experiments]
    assert len(params_a) == 2
    assert params_a == params_b


@pytest.mark.parametrize("rows", [90, 100])
def test_calibration_sides_need_20_draws(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: int
) -> None:
    # rows=90 -> calibration 30 -> select 18 (< 20). rows=100 -> calibration 35
    # -> score 14 (< 20). Both must raise before any scoring happens.
    with pytest.raises(ValueError, match="at least 20"):
        _run(tmp_path, f"rows-{rows}", _draws(rows, 3), monkeypatch)


def test_protocol_freeze_records_select_score_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # n=200 -> n_history 75, n_calibration 75, n_select 45, n_score 30.
    _, rows = _run(tmp_path, "freeze", _draws(200, 5), monkeypatch)
    freeze = [
        row["payload"]
        for row in rows
        if row["event"] == "state_transition" and row["payload"]["state"] == "PROTOCOL_FREEZE"
    ]
    assert len(freeze) == 1
    payload = freeze[0]
    assert payload["n_calibration"] == 75
    assert payload["n_select"] == 45
    assert payload["n_score"] == 30
    assert payload["n_select"] + payload["n_score"] == payload["n_calibration"]


def test_score_minus_unused_difference_interval_covers_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    diffs: list[float] = []
    for seed in range(20):
        report, _ = _run(
            tmp_path, f"seed-{seed}", _draws(200, seed), monkeypatch, target_coverage=0.99
        )
        ok = [e for e in report.experiments if e["status"] == "OK" and e["delta"] is not None]
        assert ok, f"seed {seed} produced no successful experiment"
        assert report.best_measurement is not None
        best = max(ok, key=lambda exp: float(exp["delta"]))
        score_cov = float(best["sealed_coverage"])
        unused_cov = float(report.best_measurement["coverage"])
        diffs.append(score_cov - unused_cov)
    mean = statistics.fmean(diffs)
    half_width = T_CRIT * statistics.stdev(diffs) / math.sqrt(len(diffs))
    assert abs(mean) <= half_width
