"""T-5025 (issue 482): LmStudioRuntime reads the documented models list fields."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from loto.gpu_exclusive.adapters import AdapterError, LmStudioRuntime
from loto.gpu_exclusive.models import LmStudioConfig

ENTRY: dict[str, Any] = {
    "type": "llm",
    "key": "qwen/m",
    "loaded_instances": [{"id": "qwen/m", "config": {"context_length": 4096}}],
}


class _Handler(BaseHTTPRequestHandler):
    payload: dict[str, Any] = {"models": []}
    seen: list[dict[str, str]] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _record(self, method: str) -> None:
        entry: dict[str, str] = {"method": method, "path": self.path}
        length = int(self.headers.get("Content-Length") or 0)
        if length > 0:
            entry["body"] = self.rfile.read(length).decode("utf-8")
        _Handler.seen.append(entry)

    def do_GET(self) -> None:
        self._record("GET")
        body = json.dumps(self.payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        self._record("POST")
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


def _serve(payload: dict[str, Any]) -> ThreadingHTTPServer:
    _Handler.payload = payload
    _Handler.seen.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _shutdown(server: ThreadingHTTPServer) -> None:
    server.shutdown()
    server.server_close()


def _runtime(server: ThreadingHTTPServer, allowed: list[str]) -> LmStudioRuntime:
    return LmStudioRuntime(
        LmStudioConfig(
            endpoint=f"http://127.0.0.1:{server.server_port}",
            allowed_models=allowed,
        )
    )


def test_running_is_true_for_documented_loaded_entry() -> None:
    server = _serve({"models": [ENTRY]})
    try:
        runtime = _runtime(server, ["qwen/m"])
        assert runtime.running() is True
    finally:
        _shutdown(server)


def test_stop_unloads_only_allowed_models_with_instance_id() -> None:
    denied = {"type": "llm", "key": "other/x", "loaded_instances": [{"id": "other/x"}]}
    server = _serve({"models": [ENTRY, denied]})
    try:
        runtime = _runtime(server, ["qwen/m"])
        runtime.stop()
    finally:
        _shutdown(server)
    posts = [e for e in _Handler.seen if e["method"] == "POST"]
    assert len(posts) == 1
    assert posts[0]["path"] == "/api/v1/models/unload"
    assert json.loads(posts[0]["body"]) == {"instance_id": "qwen/m"}


def test_start_after_stop_reloads_recorded_config() -> None:
    server = _serve({"models": [ENTRY]})
    try:
        runtime = _runtime(server, ["qwen/m"])
        runtime.stop()
        runtime.start()
    finally:
        _shutdown(server)
    loads = [e for e in _Handler.seen if e["path"] == "/api/v1/models/load"]
    assert len(loads) == 1
    assert loads[0].get("body"), "load must send a JSON body"
    body = json.loads(loads[0]["body"])
    assert body["model"] == "qwen/m"
    assert body["context_length"] == 4096


def test_start_without_stop_raises_and_sends_nothing() -> None:
    server = _serve({"models": [ENTRY]})
    try:
        runtime = _runtime(server, ["qwen/m"])
        with pytest.raises(AdapterError):
            runtime.start()
        assert _Handler.seen == []
    finally:
        _shutdown(server)


def test_entry_with_empty_loaded_instances_is_not_loaded() -> None:
    idle = {"type": "llm", "key": "qwen/m", "loaded_instances": []}
    server = _serve({"models": [idle]})
    try:
        runtime = _runtime(server, ["qwen/m"])
        assert runtime.running() is False
        runtime.stop()
        assert [e for e in _Handler.seen if e["method"] == "POST"] == []
    finally:
        _shutdown(server)
