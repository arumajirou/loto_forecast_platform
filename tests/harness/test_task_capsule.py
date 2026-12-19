"""OPC-04 task capsule and compaction recovery tests (TDD, written first)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from loto.harness.context.capsule import (
    CapsuleStore,
    ReconciliationState,
    RecoveryStatus,
    TaskCapsule,
)
from loto.harness.memory.factory import create_memory_store

PROJECT = "loto"
TASK = "task-1"
HEAD = "a" * 40
BASE = "b" * 40
NOW = datetime.now(UTC)


def make_store(tmp_path: Path):
    return create_memory_store(f"sqlite:///{tmp_path / 'memory.sqlite3'}")


def make_capsule(**overrides) -> TaskCapsule:
    fields: dict = {
        "capsule_id": "capsule-1",
        "project": PROJECT,
        "task_id": TASK,
        "run_id": "run-1",
        "session_id": "ses-1",
        "requirement_ids": ["REQ-1", "REQ-2"],
        "acceptance_criteria": ["AC-1", "AC-2"],
        "plan_step_ids": ["s1", "s2"],
        "completed_step_ids": ["s1"],
        "unresolved_questions": [],
        "blockers": [],
        "base_sha": BASE,
        "head_sha": HEAD,
        "changed_paths": ["src/loto/harness/context/capsule.py"],
        "diff_sha256": "c" * 64,
        "test_records": [{"command": "pytest tests/harness -q", "exit_code": 0}],
        "evidence_refs": ["evidence/ev1.txt"],
        "artifact_hashes": {"HEAD.txt": "d" * 64},
        "pending_operations": [],
        "approvals": [],
        "retry_budget": 5,
        "deadline_utc": None,
        "created_at": NOW,
        "expires_at": NOW + timedelta(hours=4),
    }
    fields.update(overrides)
    return TaskCapsule.build(**fields)


def test_persist_then_reload_roundtrip(tmp_path: Path) -> None:
    store = CapsuleStore(make_store(tmp_path))
    capsule = make_capsule()
    event_id = store.persist(capsule)
    assert event_id

    # Simulate process restart: brand-new store instance over the same file.
    reloaded = CapsuleStore(make_store(tmp_path)).reload(PROJECT, TASK)
    assert reloaded is not None
    assert reloaded.requirement_ids == capsule.requirement_ids
    assert reloaded.acceptance_criteria == capsule.acceptance_criteria
    assert reloaded.head_sha == HEAD
    assert reloaded.content_sha256 == capsule.content_sha256


def test_repersist_same_capsule_is_idempotent(tmp_path: Path) -> None:
    store = CapsuleStore(make_store(tmp_path))
    capsule = make_capsule()
    first = store.persist(capsule)
    second = store.persist(capsule)
    assert first == second
    rows = make_store(tmp_path).search_events(PROJECT, TASK, limit=50)
    assert sum(1 for row in rows if row["event_type"] == "task_capsule") == 1


def test_corrupted_payload_blocks_recovery(tmp_path: Path) -> None:
    sqlite_path = tmp_path / "memory.sqlite3"
    store = CapsuleStore(make_store(tmp_path))
    store.persist(make_capsule())
    conn = sqlite3.connect(sqlite_path)
    conn.execute(
        "UPDATE memory_events SET payload_json = ? WHERE event_type = 'task_capsule'",
        (json.dumps({"capsule": {"requirement_ids": ["FORGED"]}}),),
    )
    conn.commit()
    conn.close()
    result = CapsuleStore(make_store(tmp_path)).recover(
        PROJECT, TASK, ReconciliationState(current_head=HEAD)
    )
    assert result.status is RecoveryStatus.BLOCKED
    assert result.reason == "CORRUPTED_CAPSULE"


def test_head_divergence_blocks_recovery(tmp_path: Path) -> None:
    store = CapsuleStore(make_store(tmp_path))
    store.persist(make_capsule())
    result = store.recover(PROJECT, TASK, ReconciliationState(current_head="e" * 40))
    assert result.status is RecoveryStatus.BLOCKED
    assert result.reason == "HEAD_DIVERGED"


def test_missing_capsule_blocks_recovery(tmp_path: Path) -> None:
    store = CapsuleStore(make_store(tmp_path))
    result = store.recover(PROJECT, "unknown-task", ReconciliationState(current_head=HEAD))
    assert result.status is RecoveryStatus.BLOCKED
    assert result.reason == "MISSING_CAPSULE"


def test_stale_capsule_blocks_recovery(tmp_path: Path) -> None:
    store = CapsuleStore(make_store(tmp_path))
    store.persist(make_capsule(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    result = store.recover(PROJECT, TASK, ReconciliationState(current_head=HEAD))
    assert result.status is RecoveryStatus.BLOCKED
    assert result.reason == "STALE_CAPSULE"


def test_artifact_hash_mismatch_blocks_recovery(tmp_path: Path) -> None:
    store = CapsuleStore(make_store(tmp_path))
    store.persist(make_capsule())
    result = store.recover(
        PROJECT,
        TASK,
        ReconciliationState(current_head=HEAD, artifact_hashes={"HEAD.txt": "f" * 64}),
    )
    assert result.status is RecoveryStatus.BLOCKED
    assert result.reason == "ARTIFACT_MISMATCH"


def test_dirty_worktree_blocks_recovery(tmp_path: Path) -> None:
    store = CapsuleStore(make_store(tmp_path))
    store.persist(make_capsule())
    result = store.recover(
        PROJECT, TASK, ReconciliationState(current_head=HEAD, worktree_clean=False)
    )
    assert result.status is RecoveryStatus.BLOCKED
    assert result.reason == "WORKTREE_DIRTY"


def test_consistent_state_continues(tmp_path: Path) -> None:
    store = CapsuleStore(make_store(tmp_path))
    store.persist(make_capsule())
    result = store.recover(
        PROJECT,
        TASK,
        ReconciliationState(current_head=HEAD, artifact_hashes={"HEAD.txt": "d" * 64}),
    )
    assert result.status is RecoveryStatus.CONTINUE
    assert result.capsule is not None
    assert result.capsule.requirement_ids == ["REQ-1", "REQ-2"]


def test_generated_summary_never_replaces_protected_requirements(tmp_path: Path) -> None:
    memory = make_store(tmp_path)
    store = CapsuleStore(memory)
    capsule = make_capsule()
    store.persist(capsule)
    from loto.harness.memory.models import MemoryEvent

    memory.append_event(
        MemoryEvent(
            event_id="summary-1",
            project=PROJECT,
            task_id=TASK,
            event_type="task_summary",
            payload={
                "summary": "rewritten requirements",
                "requirement_ids": ["FORGED"],
            },
            source="opencode.compaction",
        )
    )
    reloaded = CapsuleStore(make_store(tmp_path)).reload(PROJECT, TASK)
    assert reloaded is not None
    assert reloaded.requirement_ids == ["REQ-1", "REQ-2"]
    assert reloaded.acceptance_criteria == ["AC-1", "AC-2"]


def test_invalid_capsule_rejected() -> None:
    with pytest.raises(ValueError):
        make_capsule(requirement_ids=[])
    with pytest.raises(ValueError):
        make_capsule(head_sha="not-a-sha")
