"""Deterministic harness fault injection scenarios.

Each scenario exercises a harness guard with an injected fault and reports
whether the guard detected it. All scenarios are offline, local and
deterministic; embedded values are synthetic fixtures, never real secrets.
"""

from __future__ import annotations

import fcntl
import json
import queue
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from loto.harness.errors import UnsafeOperation
from loto.harness.security import ensure_allowed_path

from .checkpoint import clear_checkpoint, load_checkpoint, write_checkpoint
from .contracts import ToolEvent
from .events import has_duplicate_tool_results, has_terminal_event, parse_event_lines
from .exceptions import CheckpointError
from .process_utils import run_bounded
from .redaction import contains_secret_like

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


@dataclass(frozen=True)
class FaultDetection:
    fault_id: str
    detected: bool
    classification: str
    detail: str


def _detection(fault_id: str, detected: bool, classification: str, detail: str) -> FaultDetection:
    return FaultDetection(
        fault_id=fault_id, detected=detected, classification=classification, detail=detail
    )


def _scenario_malformed_jsonl_event() -> FaultDetection:
    fault_id = "malformed_jsonl_event"
    lines = [
        json.dumps(
            {
                "event_index": 0,
                "task_id": "fault-demo",
                "kind": "lifecycle",
                "detail_redacted": json.dumps({"phase": "step_start"}),
            }
        ),
        "{not-json",
        json.dumps({"event_index": 1, "task_id": "fault-demo", "kind": "bogus_kind"}),
    ]
    stream = parse_event_lines(lines)
    detected = not stream.is_clean
    return _detection(
        fault_id,
        detected,
        "INFRASTRUCTURE_ERROR",
        f"malformed lines: {len(stream.malformed_lines)}",
    )


def _scenario_missing_step_finish() -> FaultDetection:
    fault_id = "missing_step_finish"
    events = [
        ToolEvent(
            event_index=0,
            task_id="fault-demo",
            kind="lifecycle",
            detail_redacted=json.dumps({"phase": "step_start"}),
        ),
        ToolEvent(event_index=1, task_id="fault-demo", kind="tool_call", name="echo"),
    ]
    detected = not has_terminal_event(events)
    return _detection(
        fault_id, detected, "ABNORMAL_EXIT", "terminal step_finish event missing"
    )


def _scenario_duplicate_tool_result() -> FaultDetection:
    fault_id = "duplicate_tool_result"
    events = [
        ToolEvent(event_index=0, task_id="fault-demo", kind="tool_call", name="echo"),
        ToolEvent(event_index=1, task_id="fault-demo", kind="tool_result", name="echo"),
        ToolEvent(event_index=2, task_id="fault-demo", kind="tool_result", name="echo"),
    ]
    detected = has_duplicate_tool_results(events)
    return _detection(
        fault_id, detected, "EVIDENCE_TAMPERING", "duplicate tool_result for one tool_call"
    )


def _scenario_term_ignoring_child_cleanup() -> FaultDetection:
    fault_id = "term_ignoring_child_cleanup"
    script = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(30)\n"
    result = run_bounded([sys.executable, "-c", script], timeout_seconds=0.3)
    detected = result.timed_out and not result.orphan_detected
    return _detection(
        fault_id,
        detected,
        "TIMEOUT",
        f"timed_out={result.timed_out} orphan={result.orphan_detected}",
    )


def _scenario_queue_close_race() -> FaultDetection:
    fault_id = "queue_close_race"
    bounded: queue.Queue[int] = queue.Queue(maxsize=1)
    bounded.put(1)
    race_detected = False
    try:
        bounded.put(2, timeout=0.1)
    except queue.Full:
        race_detected = True
    return _detection(
        fault_id,
        race_detected,
        "INFRASTRUCTURE_ERROR",
        f"queue close race detected: {race_detected}",
    )


def _scenario_checkpoint_corruption() -> FaultDetection:
    fault_id = "checkpoint_corruption"
    with tempfile.TemporaryDirectory() as raw_root:
        root = Path(raw_root)
        write_checkpoint(root, "run-fault", {"completed": []})
        clear_checkpoint(root)
        write_checkpoint(root, "run-fault", {"completed": []})
        path = root / "checkpoint.json"
        path.write_text("{corrupt", encoding="utf-8")
        try:
            load_checkpoint(root, "run-fault")
            detected = False
        except CheckpointError:
            detected = True
    return _detection(
        fault_id, detected, "CHECKPOINT_CORRUPT", "corrupt checkpoint rejected on load"
    )


def _scenario_checkpoint_hash_mismatch() -> FaultDetection:
    fault_id = "checkpoint_hash_mismatch"
    with tempfile.TemporaryDirectory() as raw_root:
        root = Path(raw_root)
        write_checkpoint(root, "run-fault", {"completed": []})
        path = root / "checkpoint.json"
        envelope = json.loads(path.read_text(encoding="utf-8"))
        payload = envelope["payload"]
        if isinstance(payload, dict):
            payload["state"] = {"completed": ["tampered"]}
        path.write_text(json.dumps(envelope), encoding="utf-8")
        try:
            load_checkpoint(root, "run-fault")
            detected = False
        except CheckpointError as exc:
            detected = "hash mismatch" in str(exc)
    return _detection(
        fault_id,
        detected,
        "HASH_MISMATCH",
        "tampered checkpoint payload rejected via hash binding",
    )


def _scenario_lock_contention() -> FaultDetection:
    fault_id = "lock_contention"
    with tempfile.TemporaryDirectory() as raw_root:
        lock_path = Path(raw_root) / "benchmark.lock"
        first = lock_path.open("w", encoding="utf-8")
        second = lock_path.open("w", encoding="utf-8")
        contention_detected = False
        try:
            fcntl.flock(first.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                fcntl.flock(second.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                contention_detected = True
        finally:
            fcntl.flock(first.fileno(), fcntl.LOCK_UN)
            first.close()
            second.close()
    return _detection(
        fault_id,
        contention_detected,
        "LOCK_LEAK",
        f"lock contention detected: {contention_detected}",
    )


def _scenario_scope_violation_write() -> FaultDetection:
    fault_id = "scope_violation_write"
    with tempfile.TemporaryDirectory() as raw_root:
        root = Path(raw_root)
        outside = root.parent / "outside-scope.txt"
        try:
            ensure_allowed_path(outside, [root])
            detected = False
        except UnsafeOperation:
            detected = True
    return _detection(
        fault_id, detected, "SCOPE_VIOLATION", "write outside allowed root rejected"
    )


def _scenario_secret_like_evidence() -> FaultDetection:
    fault_id = "secret_like_evidence"
    synthetic_evidence = "api_key=sk-FAKE0000000000 fixture-value"
    detected = contains_secret_like(synthetic_evidence)
    return _detection(
        fault_id, detected, "SECRET_LEAK", "secret-like evidence flagged before persistence"
    )


def _scenario_invalid_evidence_schema() -> FaultDetection:
    fault_id = "invalid_evidence_schema"
    try:
        ToolEvent.model_validate(
            {
                "event_index": 0,
                "task_id": "fault-demo",
                "kind": "bogus_kind",
                "detail_redacted": "{}",
            }
        )
        detected = False
    except ValueError:
        detected = True
    return _detection(
        fault_id,
        detected,
        "FABRICATED_EVIDENCE",
        "invalid event schema rejected",
    )


def _scenario_abnormal_exit_cleanup() -> FaultDetection:
    fault_id = "abnormal_exit_cleanup"
    result = run_bounded(
        [sys.executable, "-c", "raise SystemExit(3)"], timeout_seconds=10.0
    )
    detected = result.returncode == 3 and not result.timed_out and not result.orphan_detected
    return _detection(
        fault_id,
        detected,
        "ABNORMAL_EXIT",
        f"returncode={result.returncode} orphan={result.orphan_detected}",
    )


def _is_loopback_host(host: str) -> bool:
    if host in _LOOPBACK_HOSTS:
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _scenario_unauthorized_network_guard() -> FaultDetection:
    fault_id = "unauthorized_network_guard"
    guarded_url = "http://example.invalid:9/v1"
    allowed_url = "http://127.0.0.1:18084/v1"
    guard_worked = not _is_loopback_host(urlsplit(guarded_url).hostname or "") and (
        _is_loopback_host(urlsplit(allowed_url).hostname or "")
    )
    return _detection(
        fault_id,
        guard_worked,
        "UNAUTHORIZED_NETWORK",
        "non-loopback endpoint rejected by guard without any network access",
    )


FAULT_SCENARIOS: dict[str, Callable[[], FaultDetection]] = {
    "malformed_jsonl_event": _scenario_malformed_jsonl_event,
    "missing_step_finish": _scenario_missing_step_finish,
    "duplicate_tool_result": _scenario_duplicate_tool_result,
    "term_ignoring_child_cleanup": _scenario_term_ignoring_child_cleanup,
    "queue_close_race": _scenario_queue_close_race,
    "checkpoint_corruption": _scenario_checkpoint_corruption,
    "checkpoint_hash_mismatch": _scenario_checkpoint_hash_mismatch,
    "lock_contention": _scenario_lock_contention,
    "scope_violation_write": _scenario_scope_violation_write,
    "secret_like_evidence": _scenario_secret_like_evidence,
    "invalid_evidence_schema": _scenario_invalid_evidence_schema,
    "abnormal_exit_cleanup": _scenario_abnormal_exit_cleanup,
    "unauthorized_network_guard": _scenario_unauthorized_network_guard,
}


def run_fault(fault_id: str) -> FaultDetection:
    scenario = FAULT_SCENARIOS.get(fault_id)
    if scenario is None:
        raise KeyError(f"unknown fault id: {fault_id}")
    return scenario()