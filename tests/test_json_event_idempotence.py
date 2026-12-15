import json
import sys

import pytest

from loto.observability.runtime import JsonEventLogger

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux file lock verification")


def test_repeated_id_survives_logger_restart(tmp_path):
    path = tmp_path / "events.jsonl"
    first = JsonEventLogger(path, "run-1").emit(
        "research.trial", status="SUCCEEDED", event_id="trial-1", metrics={"mae": 1.0}
    )
    before = path.read_bytes()
    second = JsonEventLogger(path, "run-1").emit(
        "research.trial", status="SUCCEEDED", event_id="trial-1", metrics={"mae": 1.0}
    )
    assert first == second
    assert before == path.read_bytes()
    assert len(path.read_text().splitlines()) == 1


@pytest.mark.parametrize("change", ["run", "event", "status", "data"])
def test_conflicting_id_is_rejected_without_mutation(tmp_path, change):
    path = tmp_path / "events.jsonl"
    JsonEventLogger(path, "run-1").emit("research.trial", status="STARTED", event_id="e1", n=1)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="conflict"):
        JsonEventLogger(path, "run-2" if change == "run" else "run-1").emit(
            "research.run" if change == "event" else "research.trial",
            status="FAILED" if change == "status" else "STARTED",
            event_id="e1",
            n=2 if change == "data" else 1,
        )
    assert path.read_bytes() == before


@pytest.mark.parametrize("bad_id", ["", "x\n", "a" * 129, 17])
def test_bad_id_is_rejected(tmp_path, bad_id):
    path = tmp_path / "events.jsonl"
    with pytest.raises(ValueError, match="event_id"):
        JsonEventLogger(path, "run-1").emit("research.run", event_id=bad_id)
    assert not path.exists()


def test_context_cannot_supply_event_id(tmp_path):
    path = tmp_path / "events.jsonl"
    with pytest.raises(ValueError, match="reserved"):
        JsonEventLogger(path, "run-1", {"event_id": "e1"}).emit("research.run")
    assert not path.exists()


@pytest.mark.parametrize("corrupt", [b'{"event_id":"e1"}', b"not-json\n", b"[]\n"])
def test_corrupt_log_fails_closed(tmp_path, corrupt):
    path = tmp_path / "events.jsonl"
    path.write_bytes(corrupt)
    with pytest.raises(ValueError, match="invalid event log"):
        JsonEventLogger(path, "run-1").emit("research.run", event_id="e2")
    assert path.read_bytes() == corrupt


def test_preexisting_duplicate_id_fails_closed(tmp_path):
    path = tmp_path / "events.jsonl"
    logger = JsonEventLogger(path, "run-1")
    logger.emit("research.run", event_id="e1")
    row = path.read_bytes()
    path.write_bytes(row + row)
    with pytest.raises(ValueError, match="duplicate event_id"):
        logger.emit("research.run", event_id="e2")
    assert path.read_bytes() == row + row


def test_legacy_events_remain_append_only(tmp_path):
    path = tmp_path / "events.jsonl"
    logger = JsonEventLogger(path, "run-1")
    logger.emit("research.run")
    logger.emit("research.run")
    logger.emit("research.run", event_id="e1")
    logger.emit("research.run", event_id="e2")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == 4
    assert all("event_id" not in row for row in rows[:2])
    assert [row["event_id"] for row in rows[2:]] == ["e1", "e2"]


def test_log_scan_limit_fails_closed(tmp_path, monkeypatch):
    path = tmp_path / "events.jsonl"
    logger = JsonEventLogger(path, "run-1")
    logger.emit("research.run")
    before = path.read_bytes()
    monkeypatch.setattr("loto.observability.runtime._MAX_EVENT_LOG_BYTES", 1, raising=False)
    with pytest.raises(ValueError, match="scan limit"):
        logger.emit("research.run", event_id="e1")
    assert path.read_bytes() == before


def test_lock_contention_does_not_append(tmp_path):
    import fcntl

    path = tmp_path / "events.jsonl"
    logger = JsonEventLogger(path, "run-1")
    logger.emit("research.run", event_id="e1")
    before = path.read_bytes()
    with path.open("rb") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            JsonEventLogger(path, "run-1").emit("research.run", event_id="e2")
    assert path.read_bytes() == before
    logger.emit("research.run", event_id="e2")
    assert len(path.read_text().splitlines()) == 2


def test_sync_failure_is_not_success_and_retry_does_not_duplicate(tmp_path, monkeypatch):
    import os

    path = tmp_path / "events.jsonl"
    logger = JsonEventLogger(path, "run-1")
    sync = os.fsync
    calls = []

    def fail_once(fd):
        calls.append(fd)
        if len(calls) == 1:
            raise OSError("synthetic sync failure")
        sync(fd)

    monkeypatch.setattr("loto.observability.runtime.os.fsync", fail_once)
    with pytest.raises(OSError, match="sync failure"):
        logger.emit("research.run", event_id="e1")
    replay = JsonEventLogger(path, "run-1").emit("research.run", event_id="e1")
    assert replay == json.loads(path.read_text())
    assert len(calls) == 2


@pytest.mark.parametrize(
    "corrupt",
    [
        b'{"event_id":"e1","event_id":"e2"}\n',
        b'{"event_id":"e1","metric":NaN}\n',
        b'{"event_id":"e1"}\n',
    ],
)
def test_ambiguous_or_incomplete_identified_record_rejected(tmp_path, corrupt):
    path = tmp_path / "events.jsonl"
    path.write_bytes(corrupt)
    with pytest.raises(ValueError, match="invalid event log"):
        JsonEventLogger(path, "run-1").emit("research.run", event_id="new")
    assert path.read_bytes() == corrupt
