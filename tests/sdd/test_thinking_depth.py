"""spec 020: 思考の上限を変えるプラグインを、本物の OpenCode 2 と模擬サーバーで確かめる。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

PLUGIN = Path(__file__).parents[2] / ".opencode/plugins/thinking-depth"
OPENCODE = shutil.which("opencode")


def _is_v2() -> bool:
    if OPENCODE is None:
        return False
    shown = subprocess.run([OPENCODE, "--version"], capture_output=True, text=True, check=False)
    return shown.stdout.strip().removeprefix("opencode").strip().startswith("v2.")


pytestmark = pytest.mark.skipif(not _is_v2(), reason="OpenCode 2 is not installed")

# (道具, 引数, 思考のトークン数)。最後は道具を使わずに終わる
Step = tuple[str, dict[str, Any], int]
OK: Step = ("shell", {"command": "echo ok"}, 10)
FAIL: Step = ("shell", {"command": "exit 3"}, 10)
PRINTS_CODE: Step = ("shell", {"command": "echo 'Exit code: 3'; echo end"}, 10)
BAD_READ: Step = ("read", {"path": "missing.txt"}, 10)
NO_MATCH: Step = ("shell", {"command": "exit 1"}, 10)
THINKS: Step = ("shell", {"command": "echo ok"}, 99_999)
WRITES: Step = ("write", {"path": "new.txt", "content": "x"}, 99_999)

# context-mode の代わりに、渡された文字をそのまま返す道具
FAKE_CTX = """
const add = (tools, name) => tools.add({
  name, description: name, options: { codemode: false },
  input: { type: "object", properties: { text: { type: "string" } }, required: ["text"] },
  execute: async (input) => ({ content: input.text }),
})
export default {
  id: "fake-ctx",
  setup: (ctx) => ctx.tool.transform((tools) => {
    add(tools, "ctx_execute")
    add(tools, "ctx_batch")
  }),
}
"""


def _ctx(name: str, text: str) -> Step:
    return (name, {"text": text}, 10)


class Server(ThreadingHTTPServer):
    steps: list[Step]
    budgets: list[int | None]


class Handler(BaseHTTPRequestHandler):
    server: Server

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        delta: dict[str, Any] = {"role": "assistant", "content": "done"}
        reason, tokens = "stop", 10
        if body.get("tools"):  # 表題を作る呼び出しには道具がない
            done = len(self.server.budgets)
            self.server.budgets.append(body.get("reasoning_budget_tokens"))
            if done < len(self.server.steps):
                name, arguments, tokens = self.server.steps[done]
                call = {"name": name, "arguments": json.dumps(arguments)}
                tool = {"index": 0, "id": f"c{done}", "type": "function", "function": call}
                delta = {"role": "assistant", "reasoning_content": "考え中", "tool_calls": [tool]}
                reason = "tool_calls"
        usage = {
            "prompt_tokens": 1,
            "completion_tokens": tokens,
            "total_tokens": tokens + 1,
            "completion_tokens_details": {"reasoning_tokens": tokens},
        }
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for part in (
            {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": reason}], "usage": usage},
        ):
            chunk = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m"}
            self.wfile.write(f"data: {json.dumps(chunk | part)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


@pytest.fixture
def server() -> Iterator[Server]:
    running = Server(("127.0.0.1", 0), Handler)
    running.budgets = []
    threading.Thread(target=running.serve_forever, daemon=True).start()
    yield running
    running.shutdown()
    running.server_close()


def _config(port: int, old_format: bool) -> dict[str, Any]:
    options = {"baseURL": f"http://127.0.0.1:{port}/v1", "apiKey": "x"}
    limit = {"context": 200_000, "output": 16_384}
    if old_format:
        old_model = {"tool_call": True, "reasoning": True, "limit": limit, "variants": {"auto": {}}}
        old = {"npm": "@ai-sdk/openai-compatible", "options": options, "models": {"m": old_model}}
        return {"permission": "allow", "provider": {"local": old}}
    model = {
        "modelID": "m",
        "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
        "limit": limit,
        "variants": [{"id": "auto"}],
    }
    package = "@opencode/ai/providers/openai-compatible"
    provider = {"name": "local", "package": package, "settings": options, "models": {"m": model}}
    return {"permission": "allow", "providers": {"local": provider}}


def _run(
    server: Server, tmp_path: Path, steps: list[Step], model: str, old_format: bool = False
) -> list[dict[str, Any]]:
    server.steps = steps
    work = tmp_path / "work"
    shutil.copytree(PLUGIN, work / ".opencode/plugins/thinking-depth")
    fake = work / ".opencode/plugins/fake-ctx"
    fake.mkdir()
    (fake / "index.js").write_text(FAKE_CTX)
    (work / "opencode.json").write_text(json.dumps(_config(server.server_port, old_format)))
    home = tmp_path / "home"
    home.mkdir()
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("OPENCODE", "XDG_"))}
    result = subprocess.run(
        [str(OPENCODE), "run", "--standalone", "--auto", "-m", model, "go"],
        cwd=work,
        env=kept | {"HOME": str(home)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    log = home / "qwen4-logs/thinking-depth.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


@pytest.mark.parametrize(
    ("steps", "budgets"),
    [
        pytest.param([OK, FAIL, OK], [12272, 4096, 12272, 4096], id="deep-after-failure"),
        pytest.param([BAD_READ], [12272, 12272], id="deep-after-tool-error"),
        pytest.param([PRINTS_CODE], [12272, 4096], id="printed-code-is-no-failure"),
        pytest.param([NO_MATCH], [12272, 4096], id="no-match-is-no-failure"),
        pytest.param([THINKS, THINKS, FAIL], [12272, 4096, 2048, 12272], id="short-when-stuck"),
        pytest.param([THINKS, WRITES, OK], [12272, 4096, 4096, 4096], id="write-ends-stuck"),
    ],
)
def test_auto_changes_the_budget_per_call(
    server: Server, tmp_path: Path, steps: list[Step], budgets: list[int]
) -> None:
    rows = _run(server, tmp_path, steps, "local/m#auto")
    assert server.budgets == budgets
    assert [row["budget"] for row in rows] == budgets
    assert all(row["thinking_chars"] == 3 for row in rows[:-1])
    assert rows[-1]["thinking_chars"] == 0


def test_context_mode_results(server: Server, tmp_path: Path) -> None:
    failures = [
        _ctx("ctx_execute", "exit 1 · 1363 B\nFAILED tests/test_x.py"),
        _ctx("ctx_execute", "Timed out after 600000 ms. Fix: pass background: true."),
        _ctx("ctx_execute", "Killed by signal SIGKILL"),
        _ctx("ctx_execute", "Invalid argument language"),
        _ctx("ctx_batch", "exit 2 (command 1)\nout"),
        _ctx("ctx_batch", "exit 2\nout"),
    ]
    successes = [
        _ctx("ctx_execute", "exit 0 · 1333 B\nok"),
        _ctx("ctx_execute", "3 passed\nexit 1 · 9 B"),
        _ctx("ctx_execute", "exit 1 · 0 B"),
        _ctx("ctx_batch", "exit codes are listed below"),
    ]
    _run(server, tmp_path, failures + successes, "local/m#auto")
    assert server.budgets == [12272] + [12272] * len(failures) + [4096] * len(successes)


def test_auto_works_with_the_old_config_format(server: Server, tmp_path: Path) -> None:
    rows = _run(server, tmp_path, [THINKS, THINKS, FAIL], "local/m#auto", old_format=True)
    assert server.budgets == [12272, 4096, 2048, 12272]
    assert [row["thinking_tokens"] for row in rows] == [99_999, 99_999, 10, 10]


def test_other_conversations_are_untouched(server: Server, tmp_path: Path) -> None:
    assert _run(server, tmp_path, [OK, FAIL], "local/m") == []
    assert server.budgets == [None, None, None]
