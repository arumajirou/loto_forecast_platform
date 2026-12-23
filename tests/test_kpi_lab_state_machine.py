"""End-to-end terminal states of :class:`loto.kpi_lab.state_machine.KpiLab`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import loto.kpi_lab.state_machine as state_machine
from loto.kpi_lab.kpi import KpiDefinition
from loto.kpi_lab.state_machine import KpiLab, LabConfig, LabReport, SearchBudget


class _PassingControls:
    suspend = False
    reason = "controls behaved"

    def to_dict(self) -> dict[str, Any]:
        return {"suspend": False}


def _draws(rows: int = 200) -> np.ndarray:
    return np.random.default_rng(1).integers(0, 10, size=(rows, 3))


def _run(
    tmp_path: Path,
    *,
    draws: np.ndarray | None = None,
    budget: SearchBudget | None = None,
    llm_endpoint: str | None = None,
    **kpi: Any,
) -> tuple[LabReport, list[dict[str, Any]]]:
    definition = {"game": "numbers3", "n_tickets": 60, "target_coverage": 0.3, **kpi}
    lab = KpiLab(
        LabConfig(
            kpi=KpiDefinition(**definition),
            budget=budget or SearchBudget(max_experiments=2, n_monte_carlo=200),
            output_dir=tmp_path,
            llm_endpoint=llm_endpoint,
        )
    )
    report = lab.run(_draws() if draws is None else draws)
    lines = (lab.output_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    return report, [json.loads(line) for line in lines]


def test_infeasible_budget_stops_before_the_protocol_is_frozen(tmp_path: Path) -> None:
    report, _ = _run(tmp_path, n_tickets=1, target_coverage=0.9)

    assert report.terminal_state == "KPI_INFEASIBLE"
    assert report.states_visited == ("INIT", "FEASIBILITY_GATE", "KPI_INFEASIBLE")
    assert report.reference_arm is None


def test_raw_coverage_above_the_packing_bound_is_degenerate(tmp_path: Path) -> None:
    report, _ = _run(tmp_path, objective="raw_coverage")

    assert report.terminal_state == "KPI_MET_DEGENERATE"
    assert "PROTOCOL_FREEZE" not in report.states_visited


def test_too_few_draws_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least 60 draws"):
        _run(tmp_path, draws=_draws(40))


def test_full_search_reaches_confirmation_without_claiming_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state_machine, "run_control_suite", lambda **_: _PassingControls())

    report, _ = _run(tmp_path, target_coverage=0.99)

    assert report.terminal_state == "KPI_MET_NO_MODEL_VALUE"
    assert not report.claims_model_skill
    assert report.n_experiments == 2
    assert report.best_measurement is not None
    assert "CONFIRMATION" in report.states_visited


def test_consecutive_failures_exhaust_the_budget_and_stay_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(**_: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(state_machine, "run_control_suite", lambda **_: _PassingControls())
    monkeypatch.setattr(state_machine, "build_model_arm", fail)

    report, _ = _run(tmp_path, budget=SearchBudget(max_experiments=9, max_consecutive_failures=3))

    assert report.terminal_state == "BUDGET_EXHAUSTED"
    assert [row["status"] for row in report.experiments] == ["FAILED"] * 3
    assert {row["error"] for row in report.experiments} == {"RuntimeError: boom"}


def test_unavailable_llm_falls_back_to_grid_once_and_is_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class UnavailableResult:
        status = "UNAVAILABLE"
        error = "connection refused"
        endpoint = "http://llm.invalid"
        proposals = ()

        def to_dict(self) -> dict[str, Any]:
            return {"status": self.status}

    class UnavailableProposer:
        def __init__(self, **_: Any) -> None:
            pass

        def propose(self, **_: Any) -> UnavailableResult:
            return UnavailableResult()

    monkeypatch.setattr(state_machine, "LlmProposer", UnavailableProposer)
    monkeypatch.setattr(state_machine, "run_control_suite", lambda **_: _PassingControls())

    report, ledger = _run(tmp_path, llm_endpoint="http://llm.invalid")

    assert report.n_experiments == 2
    assert all(row["status"] == "OK" for row in report.experiments)
    assert json.dumps(ledger).count('"proposer_fallback"') == 1
