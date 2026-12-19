"""Wave G / G1: Introspection Event Contract.

Structured events for OBSERVATION, HYPOTHESIS, EVIDENCE, DECISION,
TOOL_EXECUTION, REFLECTION, LEARNING and JUDGE_VERDICT with stable identity,
parent-child correlation, UTC timestamps, schema versioning, idempotent
append, explicit status, SHA256 evidence references, bounded payloads and a
fail-closed policy against unrestricted private chain-of-thought collection.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from ..errors import HarnessError
from ..security import redact_text

SCHEMA_VERSION = "1.0"
_COT_BLOCKLIST = frozenset(
    {
        "chain_of_thought",
        "raw_reasoning",
        "internal_monologue",
        "private_reasoning",
        "raw_cot",
    }
)
_SENSITIVE_KEYS = frozenset(
    {"token", "api_key", "apikey", "secret", "password", "authorization", "cookie", "access_token"}
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_UUID_HEX = re.compile(r"^[0-9a-f]{32}$")


class IntrospectionEventError(HarnessError):
    """Raised on any contract violation."""


class OversizedPayloadError(IntrospectionEventError):
    """Payload exceeded the configured bound."""


class CoTPolicyViolation(IntrospectionEventError):
    """Private chain-of-thought content collected without explicit opt-in."""


class IntrospectionEventType(StrEnum):
    OBSERVATION = "observation"
    HYPOTHESIS = "hypothesis"
    EVIDENCE = "evidence"
    DECISION = "decision"
    TOOL_EXECUTION = "tool_execution"
    REFLECTION = "reflection"
    LEARNING = "learning"
    JUDGE_VERDICT = "judge_verdict"


class EventStatus(StrEnum):
    STARTED = "started"
    COMPLETED = "completed"
    FAILED = "failed"
    ABORTED = "aborted"


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise IntrospectionEventError(f"EMPTY_IDENTIFIER: {name}")
    return value


def _redact_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in payload.items():
        if key.lower() in _SENSITIVE_KEYS:
            result[key] = "[REDACTED]"
        elif isinstance(value, str):
            result[key] = redact_text(value)
        elif isinstance(value, Mapping):
            result[key] = _redact_payload(value)
        elif isinstance(value, list):
            result[key] = [redact_text(v) if isinstance(v, str) else v for v in value]
        else:
            result[key] = value
    return result


@dataclass(frozen=True)
class IntrospectionEvent:
    """One introspection event. Identity is stable for idempotent append."""

    event_type: IntrospectionEventType
    status: EventStatus
    run_id: str
    session_id: str
    agent_id: str
    task_id: str
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    schema_version: str = SCHEMA_VERSION
    parent_event_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    payload: dict[str, Any] = field(default_factory=dict)
    evidence_refs: list[dict[str, Any]] = field(default_factory=list)
    allow_raw_cot: bool = False

    def __post_init__(self) -> None:
        for name in ("run_id", "session_id", "agent_id", "task_id"):
            _require_text(getattr(self, name), name)
        _require_text(self.event_id, "event_id")
        if self.schema_version != SCHEMA_VERSION:
            raise IntrospectionEventError(f"UNSUPPORTED_SCHEMA_VERSION: {self.schema_version}")
        if not isinstance(self.event_type, IntrospectionEventType):
            try:
                object.__setattr__(self, "event_type", IntrospectionEventType(self.event_type))
            except ValueError as exc:
                raise IntrospectionEventError(f"INVALID_EVENT_TYPE: {exc}") from exc
        if not isinstance(self.status, EventStatus):
            try:
                object.__setattr__(self, "status", EventStatus(self.status))
            except ValueError as exc:
                raise IntrospectionEventError(f"INVALID_STATUS: {exc}") from exc
        if self.parent_event_id is not None:
            if not _UUID_HEX.fullmatch(self.parent_event_id):
                raise IntrospectionEventError("INVALID_PARENT_EVENT_ID")
        if self.created_at.tzinfo is None or self.created_at.utcoffset() != timedelta(0):
            raise IntrospectionEventError("UTC_TIMESTAMP_REQUIRED")
        if not isinstance(self.payload, dict):
            raise IntrospectionEventError("PAYLOAD_MUST_BE_OBJECT")
        if not self.allow_raw_cot:
            leaked = _COT_BLOCKLIST & {str(k).lower() for k in self.payload}
            if leaked:
                raise CoTPolicyViolation(f"PRIVATE_CHAIN_OF_THOUGHT_BLOCKED: {sorted(leaked)}")
        refs: list[dict[str, Any]] = []
        for ref in self.evidence_refs:
            if not isinstance(ref, Mapping):
                raise IntrospectionEventError("EVIDENCE_REF_MUST_BE_OBJECT")
            digest = ref.get("sha256")
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                raise IntrospectionEventError("EVIDENCE_REF_SHA256_REQUIRED")
            refs.append(dict(ref))
        object.__setattr__(self, "evidence_refs", refs)

    def to_record(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "event_type": self.event_type.value,
            "status": self.status.value,
            "run_id": self.run_id,
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "task_id": self.task_id,
            "parent_event_id": self.parent_event_id,
            "created_at": self.created_at.isoformat(),
            "payload": _redact_payload(self.payload),
            "evidence_refs": self.evidence_refs,
            "allow_raw_cot": self.allow_raw_cot,
        }


class IntrospectionJournal:
    """Append-only JSONL journal with idempotent, conflict-detecting append."""

    def __init__(self, path: str | Path, *, max_payload_bytes: int = 8192) -> None:
        if max_payload_bytes < 1:
            raise ValueError("max_payload_bytes must be positive")
        self._path = Path(path)
        self._max_payload_bytes = max_payload_bytes
        self._seen: dict[str, str] = {}
        if self._path.exists():
            for line in self._path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                    self._seen[record["event_id"]] = json.dumps(record, sort_keys=True)
                except (ValueError, KeyError, TypeError) as exc:
                    raise IntrospectionEventError(f"JOURNAL_CORRUPT: {exc}") from exc

    def append(self, event: IntrospectionEvent) -> None:
        if not isinstance(event, IntrospectionEvent):
            raise IntrospectionEventError("MALFORMED_EVENT")
        payload_bytes = len(
            json.dumps(event.payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        )
        if payload_bytes > self._max_payload_bytes:
            raise OversizedPayloadError(
                f"PAYLOAD_BOUND_EXCEEDED: {payload_bytes} > {self._max_payload_bytes}"
            )
        record = event.to_record()
        encoded = json.dumps(record, ensure_ascii=False, sort_keys=True)
        previous = self._seen.get(event.event_id)
        if previous is not None:
            if previous == encoded:
                return  # idempotent no-op
            raise IntrospectionEventError(f"EVENT_ID_CONFLICT: {event.event_id}")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(encoded + "\n")
        self._seen[event.event_id] = encoded

    def event_ids(self) -> list[str]:
        return sorted(self._seen)
