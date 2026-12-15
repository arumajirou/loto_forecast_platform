"""Structured event logging and lightweight process/resource sampling."""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from loto.data.lineage import atomic_write_json
from loto.telemetry.redaction import REDACTED, redact_mapping

_RESERVED_EVENT_FIELDS = frozenset({"timestamp", "run_id", "event", "status", "event_id"})
_EVENT_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_MAX_EVENT_LOG_BYTES = 32 * 1024 * 1024
_PRIVATE_DETAIL_FIELDS = frozenset(
    {"error", "exception", "traceback", "stderr", "stdout", "detail"}
)


def _strip_private_details(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: REDACTED
            if key.lower().replace("-", "_") in _PRIVATE_DETAIL_FIELDS
            else _strip_private_details(child)
            for key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_strip_private_details(child) for child in value]
    return value


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class JsonEventLogger:
    path: Path
    run_id: str
    context: dict[str, Any] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def emit(
        self,
        event: str,
        *,
        status: str | None = None,
        event_id: str | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        """Append an event, or replay an explicitly identified event exactly once per file.

        Identified events require a Linux-compatible advisory file lock. A corrupt
        or oversized journal, lock contention, or conflicting ID fails closed.
        The caller must supply a stable ID across retries. Legacy events remain
        append-only; this is not an external exporter exactly-once guarantee.
        """
        if _RESERVED_EVENT_FIELDS.intersection(self.context) or _RESERVED_EVENT_FIELDS.intersection(
            fields
        ):
            raise ValueError("reserved event identity fields cannot be overridden")
        if event_id is not None and (
            not isinstance(event_id, str) or not _EVENT_ID.fullmatch(event_id)
        ):
            raise ValueError("invalid event_id")
        safe_fields = _strip_private_details(redact_mapping({**self.context, **fields}))
        payload = {
            "timestamp": now_iso(),
            "run_id": self.run_id,
            "event": event,
            **safe_fields,
        }
        if status is not None:
            payload["status"] = status
        if event_id is not None:
            payload["event_id"] = event_id
        encoded = (
            json.dumps(
                payload, ensure_ascii=False, allow_nan=False, default=lambda _: "[UNSUPPORTED_TYPE]"
            ).encode("utf-8")
            + b"\n"
        )
        normalized = json.loads(encoded)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self.path.open("a+b") as stream:
            _lock_event_file(stream, required=event_id is not None)
            if event_id is not None:
                existing = _find_event(stream, normalized, len(encoded))
                if existing is not None:
                    os.fsync(stream.fileno())
                    return existing
            stream.write(encoded)
            if event_id is not None:
                stream.flush()
                os.fsync(stream.fileno())
        return normalized


def _lock_event_file(stream: BinaryIO, *, required: bool) -> None:
    try:
        import fcntl
    except ImportError:
        if required:
            raise RuntimeError("identified event locking unavailable") from None
        return
    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ValueError("non-finite JSON constant")


def _event_content(row: dict[str, Any]) -> str:
    return json.dumps(
        {key: value for key, value in row.items() if key != "timestamp"},
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    )


def _find_event(
    stream: BinaryIO, expected: dict[str, Any], append_bytes: int
) -> dict[str, Any] | None:
    size = os.fstat(stream.fileno()).st_size
    if size > _MAX_EVENT_LOG_BYTES:
        raise ValueError("event log scan limit exceeded")
    stream.seek(0)
    seen: set[str] = set()
    matched = None
    for line in stream:
        try:
            if not line.endswith(b"\n"):
                raise ValueError
            row = json.loads(
                line, object_pairs_hook=_unique_object, parse_constant=_reject_constant
            )
            if not isinstance(row, dict):
                raise ValueError
        except (ValueError, UnicodeError):
            raise ValueError("invalid event log") from None
        if "event_id" not in row:
            continue
        identity = row["event_id"]
        if (
            not isinstance(identity, str)
            or not _EVENT_ID.fullmatch(identity)
            or any(
                not isinstance(row.get(key), str) or not row[key]
                for key in ("timestamp", "run_id", "event")
            )
        ):
            raise ValueError("invalid event log")
        if identity in seen:
            raise ValueError("duplicate event_id in event log")
        seen.add(identity)
        if identity == expected["event_id"]:
            if _event_content(row) != _event_content(expected):
                raise ValueError("event_id content conflict")
            matched = row
    if matched is None and size + append_bytes > _MAX_EVENT_LOG_BYTES:
        raise ValueError("event log scan limit exceeded")
    return matched


def _process_snapshot() -> dict[str, Any]:
    result: dict[str, Any] = {
        "pid": os.getpid(),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    try:
        import psutil

        proc = psutil.Process()
        memory = proc.memory_info()
        result.update(
            {
                "cpu_percent": proc.cpu_percent(interval=None),
                "rss_bytes": int(memory.rss),
                "vms_bytes": int(memory.vms),
                "threads": proc.num_threads(),
                "children": [child.pid for child in proc.children(recursive=True)],
            }
        )
    except Exception as exc:
        result["psutil_error"] = type(exc).__name__
    return result


def _gpu_snapshot() -> dict[str, Any]:
    query = (
        "timestamp,index,uuid,name,utilization.gpu,memory.used,"
        "memory.total,temperature.gpu,power.draw"
    )
    try:
        proc = subprocess.run(
            ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception as exc:
        return {"available": False, "error": type(exc).__name__}
    if proc.returncode != 0:
        return {"available": False, "returncode": proc.returncode, "error": "nvidia_smi_failed"}
    rows = []
    for line in proc.stdout.splitlines():
        parts = [item.strip() for item in line.split(",")]
        if len(parts) >= 9:
            rows.append(
                {
                    "timestamp": parts[0],
                    "index": parts[1],
                    "uuid": parts[2],
                    "name": parts[3],
                    "utilization_gpu_percent": parts[4],
                    "memory_used_mib": parts[5],
                    "memory_total_mib": parts[6],
                    "temperature_c": parts[7],
                    "power_w": parts[8],
                }
            )
    return {"available": bool(rows), "gpus": rows}


@dataclass
class ResourceMonitor:
    output_path: Path
    interval_seconds: float = 2.0
    capture_gpu: bool = True
    _stop: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _thread: threading.Thread | None = field(default=None, init=False, repr=False)
    _samples: int = field(default=0, init=False)

    def start(self) -> ResourceMonitor:
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="loto-resource-monitor", daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.is_set():
            payload = {"timestamp": now_iso(), "process": _process_snapshot()}
            if self.capture_gpu:
                payload["gpu"] = _gpu_snapshot()
            with self.output_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
            self._samples += 1
            self._stop.wait(self.interval_seconds)

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(5.0, self.interval_seconds * 2))
        summary = {
            "path": str(self.output_path),
            "samples": self._samples,
            "stopped_at": now_iso(),
        }
        atomic_write_json(self.output_path.with_suffix(".summary.json"), summary)
        return summary

    def __enter__(self) -> ResourceMonitor:
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.stop()
