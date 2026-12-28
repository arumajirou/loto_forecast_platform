"""T-5042 (issue 484 task 2): the proposer prompt never depends on sealed data."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import loto.kpi_lab.state_machine as state_machine
from loto.kpi_lab.kpi import KpiDefinition
from loto.kpi_lab.state_machine import KpiLab, LabConfig, LabReport, SearchBudget

_PROMPTS: list[str] = []


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length))
        _PROMPTS.append(str(body["messages"][1]["content"]))
        payload = json.dumps(
            {"choices": [{"message": {"content": '[{"point_method": "mean"}]'}}]}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt: str, *args: Any) -> None:
        return


class _PassingControls:
    suspend = False
    reason = "controls behaved"

    def to_dict(self) -> dict[str, Any]:
        return {"suspend": False}


def _draws(rows: int = 200, seed: int = 1) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 10, size=(rows, 3))


def _run_lab(tmp_path: Path, draws: np.ndarray, endpoint: str | None) -> LabReport:
    lab = KpiLab(
        LabConfig(
            kpi=KpiDefinition(game="numbers3", n_tickets=60, target_coverage=0.99),
            budget=SearchBudget(max_experiments=2, n_monte_carlo=200),
            output_dir=tmp_path,
            llm_endpoint=endpoint,
        )
    )
    return lab.run(draws)


def _prompts_for(tmp_path: Path, draws: np.ndarray) -> list[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _PROMPTS.clear()
    try:
        _run_lab(tmp_path, draws, f"http://127.0.0.1:{server.server_address[1]}")
        prompts = list(_PROMPTS)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
    return prompts


def test_changing_sealed_values_leaves_the_proposer_prompt_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # n=200 -> sealed_n = max(30, int(200*0.25)) = 50, so sealed is rows 150:200.
    monkeypatch.setattr(state_machine, "run_control_suite", lambda **_: _PassingControls())
    base = _draws(200, 7)
    perturbed = base.copy()
    perturbed[150:] = 0
    prompts_a = _prompts_for(tmp_path / "a", base)
    prompts_b = _prompts_for(tmp_path / "b", perturbed)
    assert prompts_a, "the proposer was never called"
    assert len(prompts_b) == len(prompts_a)
    assert prompts_a == prompts_b


def test_sealed_window_opens_exactly_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opens: list[str] = []
    original = state_machine._SealedWindow.open

    def counting_open(self: state_machine._SealedWindow, reason: str) -> np.ndarray:
        opens.append(reason)
        return original(self, reason)

    monkeypatch.setattr(state_machine, "run_control_suite", lambda **_: _PassingControls())
    monkeypatch.setattr(state_machine._SealedWindow, "open", counting_open)
    report = _run_lab(tmp_path, _draws(200, 11), None)
    assert "CONFIRMATION" in report.states_visited
    assert len(opens) == 1
