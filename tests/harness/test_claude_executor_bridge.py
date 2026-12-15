from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

from loto.harness.agents import claude_code
from loto.harness.agents.claude_code import ClaudeCodeConfig, ClaudeCodeRunner
from loto.harness.loop.workspace import CommandResult


def test_read_only_removes_shell_and_write_tools(tmp_path: Path) -> None:
    runner = ClaudeCodeRunner(ClaudeCodeConfig(), [str(tmp_path)])
    command = runner.command("fixture", read_only=True)
    assert command[command.index("--tools") + 1] == "Read,Grep,Glob"
    allowed = command[command.index("--allowedTools") + 1 : command.index("--disallowedTools")]
    assert set(allowed) <= {"Read", "Grep", "Glob"}
    assert "Bash" in command[command.index("--disallowedTools") + 1 :]


@pytest.mark.parametrize("truncated", [False, True])
def test_agent_uses_shared_executor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    truncated: bool,
) -> None:
    calls: list[tuple[str, ...]] = []

    class FixtureExecutor:
        def __init__(self, roots: list[str], **kwargs: Any) -> None:
            assert roots == [str(tmp_path)]
            self.allowed = kwargs["allowed_commands"]

        async def run(self, args: list[str], *, cwd: str) -> CommandResult:
            assert tuple(args) in self.allowed
            calls.append(tuple(args))
            return CommandResult(
                tuple(args), cwd, 0, '{"fixture": true}', "", False, stdout_truncated=truncated
            )

    monkeypatch.setattr(claude_code, "SafeCommandRunner", FixtureExecutor)
    runner = ClaudeCodeRunner(ClaudeCodeConfig(executable=sys.executable), [str(tmp_path)])
    result = asyncio.run(runner.run("fixture", cwd=str(tmp_path), read_only=True))
    assert len(calls) == 1
    assert result["exit_code"] == (125 if truncated else 0)
    if truncated:
        assert result["stdout_truncated"]
        assert "fixture" not in result
    else:
        assert result["fixture"] is True
