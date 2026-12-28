"""T-5021 (issue 482): LmStudioRuntime unloads only allowed models and keeps tokens secret."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from loto.gpu_exclusive.adapters import AdapterError, HttpRuntime
from loto.gpu_exclusive.models import HttpRuntimeConfig

TOKEN = "sk-lmstudio-super-secret-token-xyz"


class _Handler(BaseHTTPRequestHandler):
    payload: dict[str, Any] = {"models": []}
    status: int = 200
    seen: list[dict[str, str]] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _record(self, method: str) -> None:
        entry: dict[str, str] = {"method": method, "path": self.path}
        length = int(self.headers.get("Content-Length") or 0)
        if length > 0:
            entry["body"] = self.rfile.read(length).decode("utf-8")
        entry["auth"] = self.headers.get("Authorization", "")
        _Handler.seen.append(entry)

    def do_GET(self) -> None:
        self._record("GET")
        body = json.dumps(self.payload).encode("utf-8")
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        self._record("POST")
        self.send_response(self.status)
        self.send_header("Content-Length", "0")
        self.end_headers()


def _serve(payload: dict[str, Any], *, status: int = 200) -> ThreadingHTTPServer:
    _Handler.payload = payload
    _Handler.status = status
    _Handler.seen.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _shutdown(server: ThreadingHTTPServer) -> None:
    server.shutdown()
    server.server_close()


def test_unload_body_has_correct_instance_id() -> None:
    from loto.gpu_exclusive.adapters import LmStudioRuntime
    from loto.gpu_exclusive.models import LmStudioConfig

    entry = {
        "type": "llm",
        "key": "qwen2.5-7b",
        "loaded_instances": [{"id": "qwen2.5-7b"}],
    }
    server = _serve({"models": [entry]})
    try:
        runtime = LmStudioRuntime(
            LmStudioConfig(
                endpoint=f"http://127.0.0.1:{server.server_port}",
                allowed_models=["qwen2.5-7b"],
            )
        )
        runtime.stop()
    finally:
        _shutdown(server)
    posts = [e for e in _Handler.seen if e["method"] == "POST"]
    assert len(posts) == 1
    assert posts[0]["path"] == "/api/v1/models/unload"
    assert json.loads(posts[0]["body"]) == {"instance_id": "qwen2.5-7b"}


def test_only_allowed_loaded_models_are_unloaded() -> None:
    from loto.gpu_exclusive.adapters import LmStudioRuntime
    from loto.gpu_exclusive.models import LmStudioConfig

    server = _serve(
        {
            "models": [
                {"type": "llm", "key": "allowed-1", "loaded_instances": [{"id": "allowed-1"}]},
                {"type": "llm", "key": "denied-1", "loaded_instances": [{"id": "denied-1"}]},
                {"type": "llm", "key": "allowed-2", "loaded_instances": []},
            ]
        }
    )
    try:
        runtime = LmStudioRuntime(
            LmStudioConfig(
                endpoint=f"http://127.0.0.1:{server.server_port}",
                allowed_models=["allowed-1", "allowed-2"],
            )
        )
        runtime.stop()
    finally:
        _shutdown(server)
    bodies = [json.loads(e["body"]) for e in _Handler.seen if e["path"] == "/api/v1/models/unload"]
    assert bodies == [{"instance_id": "allowed-1"}]


def test_existing_llama_swap_config_works_without_kind() -> None:
    config = HttpRuntimeConfig(
        running_url="http://127.0.0.1:1/running",
        running_contains="qwen",
        start_url="http://127.0.0.1:1/load",
        stop_url="http://127.0.0.1:1/unload",
    )
    assert HttpRuntime(config).running() is False


def test_token_is_read_from_env_never_leaks(monkeypatch: pytest.MonkeyPatch) -> None:
    from loto.gpu_exclusive.adapters import LmStudioRuntime
    from loto.gpu_exclusive.models import LmStudioConfig

    monkeypatch.setenv("T5021_TOKEN", TOKEN)
    server = _serve({"models": []}, status=500)
    try:
        runtime = LmStudioRuntime(
            LmStudioConfig(
                endpoint=f"http://127.0.0.1:{server.server_port}",
                allowed_models=["m"],
                token_env="T5021_TOKEN",
            )
        )
        with pytest.raises(AdapterError) as excinfo:
            runtime.stop()
    finally:
        _shutdown(server)
    assert TOKEN not in str(excinfo.value)
    assert len(_Handler.seen) >= 1
    assert any(e["auth"] == f"Bearer {TOKEN}" for e in _Handler.seen)
    assert all(TOKEN not in e["path"] and TOKEN not in e.get("body", "") for e in _Handler.seen)


def test_non_loopback_endpoint_is_rejected() -> None:
    from loto.gpu_exclusive.adapters import LmStudioRuntime
    from loto.gpu_exclusive.models import LmStudioConfig

    with pytest.raises(AdapterError) as excinfo:
        LmStudioRuntime(LmStudioConfig(endpoint="http://192.0.2.1:1234", allowed_models=["m"]))
    assert "loopback" in str(excinfo.value)
