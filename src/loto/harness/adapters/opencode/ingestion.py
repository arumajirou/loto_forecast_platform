"""Evidence ingestion with idempotency (OPC-03).

Persistence reuses the existing harness memory store (no new database) and
adds an append-only JSONL evidence journal with a SHA256 hash chain.
Duplicate event_id ingestion is idempotent; correlation collisions and
persistence failures fail closed.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from loto.harness.memory.factory import create_memory_store
from loto.harness.memory.models import MemoryEvent

from .config import OpenCodeAdapterSettings
from .correlation import CorrelationRegistry
from .envelope import EventEnvelope
from .redaction import stable_digest

_GENESIS = "0" * 64


class IngestResult(BaseModel):
    status: Literal["ACCEPTED", "DUPLICATE"]
    event_id: str


class EvidenceIngestor:
    def __init__(self, settings: OpenCodeAdapterSettings) -> None:
        self._settings = settings
        self._store = create_memory_store(settings.memory_database_url)
        self._registry = CorrelationRegistry(settings)

    def ingest(self, envelope: EventEnvelope) -> IngestResult:
        if self._registry.seen(envelope.event_id):
            return IngestResult(status="DUPLICATE", event_id=envelope.event_id)
        # Raises CorrelationError on collisions before any durable write.
        self._registry.register(envelope)
        record_sha256, prev_sha256 = self._append_evidence(envelope)
        self._append_memory(envelope, record_sha256)
        return IngestResult(status="ACCEPTED", event_id=envelope.event_id)

    def _evidence_path(self, run_id: str) -> Path:
        return self._settings.evidence_root / run_id / "events.jsonl"

    def _append_evidence(self, envelope: EventEnvelope) -> tuple[str, str]:
        path = self._evidence_path(envelope.run_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        prev_sha256 = _GENESIS
        seq = 0
        if path.exists():
            lines = path.read_text(encoding="utf-8").splitlines()
            seq = len(lines)
            if lines:
                prev_sha256 = json.loads(lines[-1])["record_sha256"]
        record = envelope.model_dump(mode="json")
        record_sha256 = stable_digest(json.dumps(record, ensure_ascii=False, sort_keys=True))
        line = json.dumps(
            {
                "seq": seq,
                "record": record,
                "record_sha256": record_sha256,
                "prev_sha256": prev_sha256,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
        return record_sha256, prev_sha256

    def _append_memory(self, envelope: EventEnvelope, protocol_hash: str) -> None:
        record = envelope.model_dump(mode="json")
        event = MemoryEvent(
            event_id=envelope.event_id,
            project=self._settings.project,
            task_id=envelope.task_id,
            event_type=envelope.event_name.value,
            payload={"envelope": record},
            source="opencode-adapter",
            commit_sha=envelope.git_head_after,
            protocol_hash=protocol_hash,
        )
        try:
            self._store.append_event(event)
        except sqlite3.IntegrityError:
            # Concurrent writer already persisted this event_id: idempotent.
            return

    def close(self) -> None:
        close = getattr(self._store, "close", None)
        if callable(close):
            close()
