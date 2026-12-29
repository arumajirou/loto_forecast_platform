"""T-5046 (issue 484): the reference coverage is named after the draws it was measured on."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import loto.kpi_lab.state_machine as state_machine
from loto.kpi_lab.arms import build_reference_arm
from loto.kpi_lab.kpi import KpiDefinition
from loto.kpi_lab.metrics import LabMetrics
from loto.kpi_lab.runner import run_lab
from loto.kpi_lab.state_machine import KpiLab, LabConfig, LabReport, SearchBudget

GAME = "numbers3"
N_TICKETS = 60
MC = 200
# n=200 -> sealed rows 150:200; calibration rows 75:150, select 75:120, score 120:150.
SEALED_ROWS = slice(150, 200)
SCORE_ROWS = slice(120, 150)


class _PassingControls:
    suspend = False
    reason = "controls behaved"

    def to_dict(self) -> dict[str, Any]:
        return {"suspend": False}


def _draws(rows: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 10, size=(rows, 3))


def _reference_coverage(draws: np.ndarray) -> float:
    arm = build_reference_arm(
        game=GAME,
        n_tickets=N_TICKETS,
        sealed_draws=draws,
        tolerance=1,
        construction="offset_lattice",
        seed=42,
        n_monte_carlo=MC,
    )
    return float(arm.sealed_coverage)


def _config(tmp_path: Path, name: str) -> LabConfig:
    return LabConfig(
        kpi=KpiDefinition(game=GAME, n_tickets=N_TICKETS, target_coverage=0.3),
        budget=SearchBudget(max_experiments=2, n_monte_carlo=MC),
        output_dir=tmp_path / name,
    )


def _count_opens(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    opens: list[str] = []
    original = state_machine._SealedWindow.open

    def counting_open(self: state_machine._SealedWindow, reason: str) -> np.ndarray:
        opens.append(reason)
        return original(self, reason)

    monkeypatch.setattr(state_machine, "run_control_suite", lambda **_: _PassingControls())
    monkeypatch.setattr(state_machine._SealedWindow, "open", counting_open)
    return opens


def _forced_failure(self: KpiLab, *args: Any, **kwargs: Any) -> tuple[Any, ...]:
    return (None, None, None, None, "FAILED", "forced failure", False)


def _run(
    tmp_path: Path,
    name: str,
    draws: np.ndarray,
    monkeypatch: pytest.MonkeyPatch,
    metrics: LabMetrics | None = None,
) -> tuple[LabReport, str]:
    monkeypatch.setattr(state_machine, "run_control_suite", lambda **_: _PassingControls())
    config = _config(tmp_path, name)
    report = run_lab(draws, config, metrics=metrics)
    metrics_path = config.output_dir / report.session_id / "metrics.prom"
    text = metrics_path.read_text(encoding="utf-8") if metrics_path.exists() else ""
    return report, text


def _sealed_samples(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for line in text.splitlines():
        match = re.match(r"^loto_lab_coverage\{([^}]*)\}\s+(\S+)", line)
        if match and 'source="sealed"' in match.group(1):
            arm = re.search(r'arm="([^"]+)"', match.group(1)).group(1)
            out[arm] = float(match.group(2))
    return out


def test_exported_reference_sealed_value_is_measured_on_sealed_draws(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    draws = _draws(200, 9)  # a seed whose sealed and score coverages differ
    expected_sealed = _reference_coverage(draws[SEALED_ROWS])
    expected_score = _reference_coverage(draws[SCORE_ROWS])
    assert expected_sealed != expected_score
    report, text = _run(tmp_path, "a", draws, monkeypatch, LabMetrics())
    samples = _sealed_samples(text)
    assert "A_reference" in samples
    assert samples["A_reference"] == pytest.approx(expected_sealed)
    assert report.reference_arm is not None
    assert report.reference_arm["sealed_coverage"] == pytest.approx(expected_sealed)


def test_report_holds_score_value_as_search_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    draws = _draws(200, 9)
    expected_score = _reference_coverage(draws[SCORE_ROWS])
    report, _ = _run(tmp_path, "b", draws, monkeypatch)
    assert report.reference_arm is not None
    assert report.reference_arm["search_coverage"] == pytest.approx(expected_score)


def test_successful_records_have_search_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report, _ = _run(tmp_path, "c", _draws(200, 5), monkeypatch)
    ok = [exp for exp in report.experiments if exp["status"] == "OK"]
    assert ok, "no successful experiment, so the case cannot be checked"
    for record in ok:
        coverage = record["search_coverage"]
        assert coverage is not None
        assert 0.0 <= float(coverage) <= 1.0


def test_sealed_window_opens_exactly_once_in_a_finished_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opens = _count_opens(monkeypatch)
    report, _ = _run(tmp_path, "d", _draws(200, 11), monkeypatch)
    assert "CONFIRMATION" in report.states_visited
    assert len(opens) == 1


def test_no_sealed_export_when_no_experiment_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opens = _count_opens(monkeypatch)
    monkeypatch.setattr(KpiLab, "_evaluate_proposal", _forced_failure)
    report, text = _run(tmp_path, "e", _draws(200, 13), monkeypatch, LabMetrics())
    assert report.terminal_state == "BUDGET_EXHAUSTED"
    assert len(opens) == 0
    assert "A_reference" not in _sealed_samples(text)
