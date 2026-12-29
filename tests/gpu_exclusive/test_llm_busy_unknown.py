"""T-5026 (issue 482): a runtime without a busy check is unknown and is never stopped."""

from __future__ import annotations

import http.server
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

from loto.gpu_exclusive.adapters import HttpRuntime
from loto.gpu_exclusive.models import (
    ForecastJobConfig,
    GpuProbeConfig,
    HttpRuntimeConfig,
    SupervisorConfig,
)
from loto.gpu_exclusive.supervisor import ExclusiveGpuSupervisor


class _NoBusyRuntime:
    """LLM runtime object that has no `busy` attribute at all."""

    def __init__(self) -> None:
        self.live = True
        self.stops = 0
        self.starts = 0

    def running(self) -> bool:
        return self.live

    def stop(self) -> None:
        self.stops += 1
        self.live = False

    def start(self) -> None:
        self.starts += 1
        self.live = True

    def wait_running(self, expected: bool) -> None:
        assert self.live is expected


class _Gpu:
    def wait_free(self) -> SimpleNamespace:
        return SimpleNamespace(index=0, uuid="synthetic-gpu", memory_used_mib=100)


def _config(tmp_path: Path) -> SupervisorConfig:
    return SupervisorConfig(
        qwen=HttpRuntimeConfig(
            running_url="http://127.0.0.1:1/running",
            running_contains="qwen",
            start_url="http://127.0.0.1:1/start",
            stop_url="http://127.0.0.1:1/stop",
            poll_interval_seconds=0.01,
        ),
        gpu=GpuProbeConfig(free_timeout_seconds=0.1),
        forecast=ForecastJobConfig(
            command=[sys.executable, "-c", "print('forecast ok')"],
            cwd=tmp_path,
            timeout_seconds=5,
        ),
        output_dir=tmp_path / "out",
        lock_path=tmp_path / "lock",
    )


def test_runtime_without_busy_is_blocked_and_never_stopped(tmp_path: Path) -> None:
    supervisor = ExclusiveGpuSupervisor(_config(tmp_path))
    runtime = _NoBusyRuntime()
    supervisor.runtime = runtime  # type: ignore[assignment]
    supervisor.gpu = _Gpu()  # type: ignore[assignment]

    result = supervisor.run()

    assert runtime.stops == 0
    assert result["status"] == "FAILED"
    assert "BLOCKED_LLM_BUSY" in str(result["failure"])
    assert result["forecast_exit_code"] is None


def test_runtime_without_busy_stops_when_interrupt_allowed(tmp_path: Path) -> None:
    supervisor = ExclusiveGpuSupervisor(_config(tmp_path), allow_interrupt=True)
    runtime = _NoBusyRuntime()
    supervisor.runtime = runtime  # type: ignore[assignment]
    supervisor.gpu = _Gpu()  # type: ignore[assignment]

    result = supervisor.run()

    assert runtime.stops == 1
    assert runtime.starts == 1
    assert result["status"] == "PASS"


def _serve(body: bytes, status: int = 200) -> tuple[http.server.HTTPServer, str]:
    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: object) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/busy"


def _http_config(busy_url: str | None = None) -> HttpRuntimeConfig:
    fields: dict[str, str | None] = {
        "running_url": "http://127.0.0.1:1/running",
        "running_contains": "qwen",
        "start_url": "http://127.0.0.1:1/start",
        "stop_url": "http://127.0.0.1:1/stop",
        "busy_url": busy_url,
    }
    return HttpRuntimeConfig(**fields)


def test_http_busy_true_when_any_slot_processing() -> None:
    server, url = _serve(json.dumps([{"is_processing": False}, {"is_processing": True}]).encode())
    try:
        assert HttpRuntime(_http_config(busy_url=url)).busy() is True
    finally:
        server.shutdown()
        server.server_close()


def test_http_busy_false_when_all_slots_idle() -> None:
    server, url = _serve(json.dumps([{"is_processing": False}, {"is_processing": False}]).encode())
    try:
        assert HttpRuntime(_http_config(busy_url=url)).busy() is False
    finally:
        server.shutdown()
        server.server_close()


def test_http_busy_none_without_url_or_on_error() -> None:
    assert HttpRuntime(_http_config()).busy() is None

    server, url = _serve(b"not json", status=500)
    try:
        assert HttpRuntime(_http_config(busy_url=url)).busy() is None
    finally:
        server.shutdown()
        server.server_close()

    server, url = _serve(b"<html>broken</html>")
    try:
        assert HttpRuntime(_http_config(busy_url=url)).busy() is None
    finally:
        server.shutdown()
        server.server_close()
