"""OPC-03: ingestion idempotency, JSONL evidence chain, reuse of memory store."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from loto.harness.adapters.opencode.config import OpenCodeAdapterSettings
from loto.harness.adapters.opencode.envelope import EventEnvelope
from loto.harness.adapters.opencode.errors import CorrelationError
from loto.harness.adapters.opencode.ingestion import EvidenceIngestor


def _envelope(**overrides: object) -> EventEnvelope:
    base: dict[str, object] = {
        "schema_version": "1.0",
        "event_id": "evt-1",
        "timestamp_utc": "2026-12-19T04:00:00Z",
        "event_name": "opencode.tool.completed",
        "status": "PASS",
        "run_id": "run-1",
        "task_id": "task-1",
        "session_id": "ses-1",
        "measurement_source": "unavailable",
    }
    base.update(overrides)
    return EventEnvelope.model_validate(base)


def _ingestor(tmp_path: Path) -> EvidenceIngestor:
    settings = OpenCodeAdapterSettings(
        evidence_root=tmp_path / "evidence",
        memory_database_url=f"sqlite:///{tmp_path / 'memory.sqlite3'}",
    )
    return EvidenceIngestor(settings)


def test_ingest_accepts_and_persists(tmp_path: Path) -> None:
    ingestor = _ingestor(tmp_path)
    result = ingestor.ingest(_envelope())
    assert result.status == "ACCEPTED"
    events_path = tmp_path / "evidence" / "run-1" / "events.jsonl"
    assert events_path.exists()
    line = json.loads(events_path.read_text(encoding="utf-8").splitlines()[0])
    assert line["record"]["event_id"] == "evt-1"
    assert len(line["record_sha256"]) == 64
    assert line["prev_sha256"] == "0" * 64
    ingestor.close()


def test_duplicate_event_id_is_idempotent(tmp_path: Path) -> None:
    ingestor = _ingestor(tmp_path)
    assert ingestor.ingest(_envelope()).status == "ACCEPTED"
    dup = ingestor.ingest(_envelope())
    assert dup.status == "DUPLICATE"
    events_path = tmp_path / "evidence" / "run-1" / "events.jsonl"
    assert len(events_path.read_text(encoding="utf-8").splitlines()) == 1
    ingestor.close()


def test_hash_chain_links_records(tmp_path: Path) -> None:
    ingestor = _ingestor(tmp_path)
    ingestor.ingest(_envelope())
    ingestor.ingest(_envelope(event_id="evt-2", event_name="opencode.shell.completed"))
    lines = (
        (tmp_path / "evidence" / "run-1" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    )
    first, second = json.loads(lines[0]), json.loads(lines[1])
    assert second["prev_sha256"] == first["record_sha256"]
    ingestor.close()


def test_correlation_rejection_blocks_write(tmp_path: Path) -> None:
    ingestor = _ingestor(tmp_path)
    ingestor.ingest(_envelope())
    with pytest.raises(CorrelationError):
        ingestor.ingest(_envelope(event_id="evt-2", run_id="run-2"))
    events_path = tmp_path / "evidence" / "run-1" / "events.jsonl"
    assert len(events_path.read_text(encoding="utf-8").splitlines()) == 1
    ingestor.close()


def test_memory_store_received_event(tmp_path: Path) -> None:
    from loto.harness.memory.factory import create_memory_store

    ingestor = _ingestor(tmp_path)
    ingestor.ingest(_envelope())
    store = create_memory_store(f"sqlite:///{tmp_path / 'memory.sqlite3'}")
    hits = store.search_events("loto", "opencode.tool.completed")  # type: ignore[attr-defined]
    assert len(hits) == 1
    assert hits[0]["task_id"] == "task-1"
    ingestor.close()


def test_jsonl_write_failure_is_fail_closed(tmp_path: Path) -> None:
    settings = OpenCodeAdapterSettings(
        evidence_root=tmp_path / "evidence",
        memory_database_url=f"sqlite:///{tmp_path / 'memory.sqlite3'}",
    )
    ingestor = EvidenceIngestor(settings)
    # Pre-create the evidence file as a directory to force an OS-level failure.
    blocked = tmp_path / "evidence" / "run-1"
    blocked.mkdir(parents=True)
    (blocked / "events.jsonl").mkdir()
    with pytest.raises(OSError):
        ingestor.ingest(_envelope())
    ingestor.close()
