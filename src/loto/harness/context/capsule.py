"""OPC-04 protected task capsule: persist before compaction, recover on resume.

Reuses the existing harness memory store (no new database) and SHA256 helpers
from ``loto.harness.security``. A capsule snapshot is written before
compaction; recovery revalidates content hash, staleness, Git HEAD, worktree
and artifact hashes and fails closed (BLOCKED) instead of auto-continuing.
Generated summaries are never accepted as replacements for the protected
requirements captured in the capsule.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from loto.harness.memory.models import MemoryEvent
from loto.harness.security import sha256_text

SCHEMA_VERSION = "1.0"
CAPSULE_EVENT_TYPE = "task_capsule"
CAPSULE_SOURCE = "harness.context.capsule"

_SHA_RE = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class TestRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(min_length=1)
    exit_code: int


class TaskCapsule(BaseModel):
    """Immutable protected task snapshot; extra fields are rejected."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=SCHEMA_VERSION, pattern=r"^1\.0$")
    capsule_id: str = Field(min_length=1)
    project: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    session_id: str = ""
    requirement_ids: list[str] = Field(min_length=1)
    acceptance_criteria: list[str] = Field(min_length=1)
    plan_step_ids: list[str] = Field(default_factory=list)
    completed_step_ids: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    base_sha: str
    head_sha: str
    changed_paths: list[str] = Field(default_factory=list)
    diff_sha256: str | None = None
    test_records: list[TestRecord] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    artifact_hashes: dict[str, str] = Field(default_factory=dict)
    pending_operations: list[str] = Field(default_factory=list)
    approvals: list[str] = Field(default_factory=list)
    retry_budget: int = Field(default=0, ge=0)
    deadline_utc: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None
    content_sha256: str

    @model_validator(mode="after")
    def _validate_hashes(self) -> TaskCapsule:
        for field in ("base_sha", "head_sha"):
            if not _SHA_RE.match(getattr(self, field)):
                raise ValueError(f"{field} must be 40/64-char lowercase hex")
        if self.diff_sha256 is not None and not _SHA256_RE.match(self.diff_sha256):
            raise ValueError("diff_sha256 must be 64-char lowercase hex")
        if not _SHA256_RE.match(self.content_sha256):
            raise ValueError("content_sha256 must be 64-char lowercase hex")
        for name, digest in self.artifact_hashes.items():
            if not _SHA256_RE.match(digest):
                raise ValueError(f"artifact hash {name} must be 64-char lowercase hex")
        return self

    @classmethod
    def build(cls, **fields: Any) -> TaskCapsule:  # noqa: ANN401
        """Compute the canonical content hash over every field but itself."""
        payload = {key: value for key, value in fields.items() if key != "content_sha256"}
        capsule = cls(**payload, content_sha256="0" * 64)  # type: ignore[arg-type]
        digest = sha256_text(capsule.canonical_payload())
        return capsule.model_copy(update={"content_sha256": digest})

    def canonical_payload(self) -> str:
        data = self.model_dump(mode="json")
        data.pop("content_sha256", None)
        return json.dumps(data, ensure_ascii=False, sort_keys=True)


class ReconciliationState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_head: str | None = None
    artifact_hashes: dict[str, str] | None = None
    worktree_clean: bool = True


class RecoveryStatus(StrEnum):
    CONTINUE = "CONTINUE"
    BLOCKED = "BLOCKED"


class RecoveryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: RecoveryStatus
    reason: str | None = None
    capsule: TaskCapsule | None = None


class CapsuleStore:
    """Durable capsule persistence and fail-closed recovery via memory store."""

    def __init__(self, memory_store: Any) -> None:  # noqa: ANN401
        self._store = memory_store

    def persist(self, capsule: TaskCapsule) -> str:
        row = self._latest_capsule_row(capsule.project, capsule.task_id)
        if row is not None:
            stored = row["payload"].get("capsule", {})
            if stored.get("content_sha256") == capsule.content_sha256:
                return str(row["event_id"])
        event_id = f"capsule-{sha256_text(capsule.task_id)[:16]}-{capsule.content_sha256[:16]}"
        self._store.append_event(
            MemoryEvent(
                event_id=event_id,
                project=capsule.project,
                task_id=capsule.task_id,
                event_type=CAPSULE_EVENT_TYPE,
                payload={"capsule": capsule.model_dump(mode="json")},
                source=CAPSULE_SOURCE,
                commit_sha=capsule.head_sha,
                protocol_hash=capsule.content_sha256,
            )
        )
        return event_id

    def reload(self, project: str, task_id: str) -> TaskCapsule | None:
        row = self._latest_capsule_row(project, task_id)
        if row is None:
            return None
        return TaskCapsule.model_validate(row["payload"]["capsule"])

    def recover(
        self,
        project: str,
        task_id: str,
        state: ReconciliationState,
    ) -> RecoveryResult:
        row = self._latest_capsule_row(project, task_id)
        if row is None:
            return RecoveryResult(status=RecoveryStatus.BLOCKED, reason="MISSING_CAPSULE")
        try:
            capsule = TaskCapsule.model_validate(row["payload"]["capsule"])
        except ValueError:
            return RecoveryResult(status=RecoveryStatus.BLOCKED, reason="CORRUPTED_CAPSULE")
        if capsule.content_sha256 != sha256_text(capsule.canonical_payload()):
            return RecoveryResult(status=RecoveryStatus.BLOCKED, reason="CORRUPTED_CAPSULE")
        if capsule.expires_at is not None and capsule.expires_at < datetime.now(UTC):
            return RecoveryResult(status=RecoveryStatus.BLOCKED, reason="STALE_CAPSULE")
        if state.current_head is not None and state.current_head != capsule.head_sha:
            return RecoveryResult(status=RecoveryStatus.BLOCKED, reason="HEAD_DIVERGED")
        if not state.worktree_clean:
            return RecoveryResult(status=RecoveryStatus.BLOCKED, reason="WORKTREE_DIRTY")
        for name, digest in (state.artifact_hashes or {}).items():
            expected = capsule.artifact_hashes.get(name)
            if expected is not None and expected != digest:
                return RecoveryResult(status=RecoveryStatus.BLOCKED, reason="ARTIFACT_MISMATCH")
        return RecoveryResult(status=RecoveryStatus.CONTINUE, capsule=capsule)

    def _latest_capsule_row(self, project: str, task_id: str) -> dict | None:
        # Search by event_type (stable column) so a tampered payload_json that
        # no longer contains the task id is still found and rejected downstream.
        rows = self._store.search_events(project, CAPSULE_EVENT_TYPE, limit=50)
        for row in rows:  # search_events returns newest first
            if row["event_type"] == CAPSULE_EVENT_TYPE and row["task_id"] == task_id:
                return row
        return None
