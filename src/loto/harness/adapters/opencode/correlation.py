"""Correlation hierarchy validation (DETAILED_DESIGN.md §4).

Hierarchy: task_id → run_id → session_id → trace_id → span_id → event_id.
Identity collisions and mismatched run/task relationships are rejected.
Identifiers are never used as Prometheus labels.
"""

from __future__ import annotations

import json
import re
from typing import Literal

from .config import OpenCodeAdapterSettings
from .envelope import EventEnvelope
from .errors import CorrelationError
from .redaction import stable_digest

_TRACE_RE = re.compile(r"^[0-9a-f]{32}$")
_SPAN_RE = re.compile(r"^[0-9a-f]{16}$")

RegisterOutcome = Literal["new", "consistent"]


def _fingerprint(envelope: EventEnvelope) -> str:
    record = envelope.model_dump(mode="json", exclude={"event_id"})
    return stable_digest(json.dumps(record, ensure_ascii=False, sort_keys=True))


class CorrelationRegistry:
    """In-memory registry detecting collisions across ingested envelopes."""

    def __init__(self, settings: OpenCodeAdapterSettings) -> None:
        self._settings = settings
        self._run_tasks: dict[str, set[str]] = {}
        self._task_run: dict[str, str] = {}
        self._event_fingerprints: dict[str, str] = {}

    def seen(self, event_id: str) -> bool:
        return event_id in self._event_fingerprints

    def register(self, envelope: EventEnvelope) -> RegisterOutcome:
        run_id, task_id, session_id = (
            envelope.run_id,
            envelope.task_id,
            envelope.session_id,
        )
        if not run_id or not task_id:
            raise CorrelationError("run_id and task_id must be non-empty")
        if envelope.parent_task_id == task_id:
            raise CorrelationError("parent_task_id must not equal task_id")
        if session_id and session_id in (run_id, task_id):
            raise CorrelationError("session_id must not impersonate run/task ids")
        if envelope.trace_id is not None and not _TRACE_RE.match(envelope.trace_id):
            raise CorrelationError("trace_id must be 32-char lowercase hex")
        if envelope.span_id is not None and not _SPAN_RE.match(envelope.span_id):
            raise CorrelationError("span_id must be 16-char lowercase hex")

        fingerprint = _fingerprint(envelope)
        existing = self._event_fingerprints.get(envelope.event_id)
        if existing is not None:
            if existing != fingerprint:
                raise CorrelationError(
                    f"event_id {envelope.event_id!r} replayed with different payload"
                )
            return "consistent"

        known_run = self._task_run.get(task_id)
        if known_run is not None and known_run != run_id:
            raise CorrelationError(f"task_id {task_id!r} already bound to run {known_run!r}")

        relationship_known = task_id in self._task_run or run_id in self._run_tasks
        self._run_tasks.setdefault(run_id, set()).add(task_id)
        self._task_run[task_id] = run_id
        self._event_fingerprints[envelope.event_id] = fingerprint
        return "consistent" if relationship_known else "new"
