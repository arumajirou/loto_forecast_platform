"""T-5024 (issue 482): --preflight reports GPU state read-only and stops nothing."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from loto.gpu_exclusive import adapters, cli
from loto.gpu_exclusive.models import (
    ForecastJobConfig,
    GpuProbeConfig,
    HttpRuntimeConfig,
    SupervisorConfig,
)

# Hand-picked rows: snapshot used=100, free=900, total=1000; one process uses 100 MiB.
SNAPSHOT_ROW = "0, GPU-test, 100, 900, 1000\n"
PROCESS_ROW = "GPU-test, 4242, lmstudio-server, 100\n"


def _fake_nvidia_smi(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        stdout = PROCESS_ROW if "compute-apps" in command[1] else SNAPSHOT_ROW
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(adapters.subprocess, "run", run)


class _Handler(BaseHTTPRequestHandler):
    seen: ClassVar[list[tuple[str, str]]] = []
    live: ClassVar[bool] = True

    def _record(self) -> None:
        type(self).seen.append((self.command, self.path))
        if self.command == "GET" and self.path == "/running" and self.live:
            body = b'{"model":"qwen","status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = _record

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture()
def server() -> ThreadingHTTPServer:
    _Handler.seen = []
    _Handler.live = True
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _config(tmp_path: Path, port: int) -> SupervisorConfig:
    base = f"http://127.0.0.1:{port}"
    return SupervisorConfig(
        qwen=HttpRuntimeConfig(
            running_url=f"{base}/running",
            running_contains="qwen",
            start_url=f"{base}/start",
            stop_url=f"{base}/stop",
            timeout_seconds=2.0,
            poll_interval_seconds=0.01,
        ),
        gpu=GpuProbeConfig(free_timeout_seconds=2.0, poll_interval_seconds=0.01, stable_samples=1),
        forecast=ForecastJobConfig(
            command=[sys.executable, "-c", "raise SystemExit(3)"],
            cwd=tmp_path,
            timeout_seconds=5,
            terminate_grace_seconds=1,
        ),
        output_dir=tmp_path / "out",
    )


def _run_preflight(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    server: ThreadingHTTPServer,
) -> dict[str, object]:
    _fake_nvidia_smi(monkeypatch)
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(_config(tmp_path, int(server.server_address[1])).model_dump(mode="json")),
        encoding="utf-8",
    )
    assert cli.main(["--config", str(config_path), "--preflight"]) == 0
    return json.loads(capsys.readouterr().out)


def test_preflight_reports_state_and_sends_only_get_requests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    server: ThreadingHTTPServer,
) -> None:
    payload = _run_preflight(tmp_path, monkeypatch, capsys, server)
    assert payload["free_memory_mib"] == 900
    assert payload["processes"] == [
        {"pid": 4242, "process_name": "lmstudio-server", "used_memory_mib": 100}
    ]
    assert payload["llm_running"] is True
    assert payload["required_mib"] == 100
    assert _Handler.seen and all(method == "GET" for method, _ in _Handler.seen)
    assert {path for _, path in _Handler.seen} == {"/running"}
    assert not (tmp_path / "out" / "result.json").exists()


def test_preflight_of_stopped_runtime_is_still_get_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    server: ThreadingHTTPServer,
) -> None:
    _Handler.live = False
    payload = _run_preflight(tmp_path, monkeypatch, capsys, server)
    assert payload["llm_running"] is False
    assert payload["free_memory_mib"] == 900
    assert payload["processes"] == [
        {"pid": 4242, "process_name": "lmstudio-server", "used_memory_mib": 100}
    ]
    assert _Handler.seen and all(method == "GET" for method, _ in _Handler.seen)
    assert {path for _, path in _Handler.seen} == {"/running"}
