import json
from types import SimpleNamespace

import pytest

from loto.observability.runtime import JsonEventLogger, _gpu_snapshot, _process_snapshot

MARKER = "synthetic-example-value"


@pytest.mark.parametrize("key", ["run_id", "timestamp", "event", "status"])
def test_context_cannot_override_event_identity(tmp_path, key):
    path = tmp_path / "events.jsonl"
    logger = JsonEventLogger(path, "run-1", {key: "wrong"})
    with pytest.raises(ValueError, match="reserved"):
        logger.emit("research.run", status="STARTED")
    assert not path.exists()


@pytest.mark.parametrize("key", ["run_id", "timestamp"])
def test_fields_cannot_override_event_identity(tmp_path, key):
    path = tmp_path / "events.jsonl"
    logger = JsonEventLogger(path, "run-1")
    with pytest.raises(ValueError, match="reserved"):
        logger.emit("research.run", **{key: "wrong"})
    assert not path.exists()


def test_redacted_event_preserves_correlation(tmp_path):
    path = tmp_path / "events.jsonl"
    context = {"task_id": "task-1", "password": MARKER}
    logger = JsonEventLogger(path, "run-1", context)
    payload = logger.emit(
        "research.trial",
        status="FAILED",
        error=MARKER,
        nested={"token": MARKER, "actual": [1, 2, 3], "detail": MARKER},
        metrics={"mae": 1.0},
    )
    raw = path.read_text()
    assert MARKER not in raw
    assert json.loads(raw) == payload
    assert payload["run_id"] == "run-1"
    assert payload["task_id"] == "task-1"
    assert payload["status"] == "FAILED"
    assert payload["metrics"] == {"mae": 1.0}
    assert context["password"] == MARKER


def test_unknown_objects_not_stringified(tmp_path):
    class Unsafe:
        def __str__(self):
            return MARKER

    path = tmp_path / "events.jsonl"
    payload = JsonEventLogger(path, "run-1").emit("research.run", unknown=Unsafe())
    assert MARKER not in path.read_text()
    assert payload["unknown"] == "[UNSUPPORTED_TYPE]"


def test_nonfinite_rejected_before_append(tmp_path):
    path = tmp_path / "events.jsonl"
    logger = JsonEventLogger(path, "run-1")
    logger.emit("research.run", status="STARTED")
    original = path.read_bytes()
    with pytest.raises(ValueError):
        logger.emit("research.run", metric=float("nan"))
    assert path.read_bytes() == original


def test_process_error_does_not_publish_raw_text(monkeypatch):
    def fail():
        raise RuntimeError(MARKER)

    monkeypatch.setitem(__import__("sys").modules, "psutil", SimpleNamespace(Process=fail))
    snapshot = _process_snapshot()
    assert snapshot["psutil_error"] == "RuntimeError"
    assert MARKER not in repr(snapshot)


def test_gpu_subprocess_error_does_not_publish_raw_text(monkeypatch):
    monkeypatch.setattr(
        "loto.observability.runtime.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stderr=MARKER),
    )
    snapshot = _gpu_snapshot()
    assert snapshot["available"] is False
    assert snapshot["returncode"] == 1
    assert MARKER not in repr(snapshot)
