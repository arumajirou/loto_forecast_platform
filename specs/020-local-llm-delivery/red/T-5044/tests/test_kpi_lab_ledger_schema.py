"""T-5044 (issue 484 task 4): old ledger records are recognised and never rewritten."""

from __future__ import annotations

import json
from pathlib import Path

from loto.kpi_lab.ledger import GENESIS_HASH, ExperimentLedger, LedgerEntry


def _write_old_ledger(path: Path) -> str:
    entry = LedgerEntry(
        sequence=1,
        recorded_at="2026-12-28T00:00:00Z",
        event="experiment",
        session_id="lab-old",
        payload={"sealed_coverage": 0.5, "reference_coverage": 0.4},
        previous_hash=GENESIS_HASH,
        schema_version="1.0.0",
    )
    entry = LedgerEntry(
        sequence=entry.sequence,
        recorded_at=entry.recorded_at,
        event=entry.event,
        session_id=entry.session_id,
        payload=entry.payload,
        previous_hash=entry.previous_hash,
        entry_hash=entry.compute_hash(),
        schema_version=entry.schema_version,
    )
    line = json.dumps(entry.to_dict())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(line + "\n", encoding="utf-8")
    return line


def test_old_records_are_recognised_and_not_rewritten(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    old_line = _write_old_ledger(path)
    before = path.read_bytes()

    ledger = ExperimentLedger(path, session_id="lab-new")
    entries = list(ledger)
    assert len(entries) == 1
    assert entries[0].schema_version == "1.0.0"
    assert entries[0].is_legacy is True
    assert entries[0].payload == {"sealed_coverage": 0.5, "reference_coverage": 0.4}
    assert ledger.verify().valid is True
    assert path.read_bytes() == before

    ledger.append("experiment", {"search_coverage": 0.6})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == old_line
    assert len(lines) == 2
