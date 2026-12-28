"""T-5043 (issue 484 task 3): canonical identity decides duplicates; duplicates stop the search."""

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
from loto.kpi_lab.proposer import GridProposer, validate_proposal
from loto.kpi_lab.state_machine import KpiLab, LabConfig, LabReport, SearchBudget

REPEAT = '[{"point_method": "mean"}]'


class _RepeatHandler(BaseHTTPRequestHandler):
    """Answers every request with the same single proposal."""

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        payload = json.dumps({"choices": [{"message": {"content": REPEAT}}]})
        raw = payload.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt: str, *args: Any) -> None:
        return


class _PassingControls:
    suspend = False
    reason = "controls behaved"

    def to_dict(self) -> dict[str, Any]:
        return {"suspend": False}


def _draws(rows: int = 200, seed: int = 3) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 10, size=(rows, 3))


def _run_repeat_lab(tmp_path: Path) -> LabReport:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RepeatHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        lab = KpiLab(
            LabConfig(
                kpi=KpiDefinition(game="numbers3", n_tickets=60, target_coverage=0.99),
                budget=SearchBudget(max_experiments=2, n_monte_carlo=200),
                output_dir=tmp_path,
                llm_endpoint=f"http://127.0.0.1:{server.server_address[1]}",
            )
        )
        return lab.run(_draws())
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_first_twelve_default_proposals_have_distinct_identity() -> None:
    from loto.kpi_lab.proposer import canonical_parameters

    result = GridProposer().propose(count=12)
    assert result.status == "ACCEPTED"
    assert len(result.proposals) == 12
    identities = [canonical_parameters(p.parameters) for p in result.proposals]
    assert len(set(identities)) == 12


def test_duplicate_only_proposer_stops_and_logs_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state_machine, "run_control_suite", lambda **_: _PassingControls())
    report = _run_repeat_lab(tmp_path / "run")
    ledger = Path(report.ledger_path).read_text(encoding="utf-8")
    assert "DUPLICATE" in ledger
    assert report.n_experiments == 1
    assert len(report.experiments) == 1


def test_legacy_proposal_with_seasonal_naive_still_loads() -> None:
    proposal, rejection = validate_proposal(
        {"point_method": "seasonal_naive", "window": 10},
        source="legacy-config",
        proposal_id="legacy-0",
    )
    assert rejection is None
    assert proposal is not None
    assert proposal.parameters == {"point_method": "seasonal_naive", "window": 10}
    assert proposal.source == "legacy-config"
