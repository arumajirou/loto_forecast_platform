"""Deterministic fake model and tool doubles for harness-only lanes.

No network access is performed: scripted replies are keyed by task id and the
registry validates tool names against an explicit allowlist.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from .exceptions import InfrastructureError


@dataclass(frozen=True)
class FakeRequest:
    task_id: str
    messages: tuple[tuple[str, str], ...]
    max_tokens: int


@dataclass(frozen=True)
class FakeReply:
    content: str
    finish_reason: str = "stop"
    prompt_tokens: int = 0
    completion_tokens: int = 0


def estimate_completion_tokens(content: str) -> int:
    return max(1, len(content) // 4)


class FakeModelAdapter:
    def __init__(self, scripts: Mapping[str, Sequence[str]]) -> None:
        self._scripts: dict[str, list[str]] = {
            key: list(values) for key, values in scripts.items()
        }
        self._cursors: dict[str, int] = {}
        self.requests: list[FakeRequest] = []

    def chat(
        self,
        task_id: str,
        messages: Sequence[tuple[str, str]],
        *,
        max_tokens: int = 512,
    ) -> FakeReply:
        self.requests.append(
            FakeRequest(
                task_id=task_id,
                messages=tuple((role, content) for role, content in messages),
                max_tokens=max_tokens,
            )
        )
        script = self._scripts.get(task_id)
        if script is None:
            raise InfrastructureError(f"no scripted response for task {task_id!r}")
        cursor = self._cursors.get(task_id, 0)
        if cursor >= len(script):
            raise InfrastructureError(f"script exhausted for task {task_id!r}")
        self._cursors[task_id] = cursor + 1
        content = script[cursor]
        return FakeReply(
            content=content,
            finish_reason="stop",
            prompt_tokens=sum(len(text) // 4 for _, text in messages),
            completion_tokens=estimate_completion_tokens(content),
        )

    @property
    def generated_tokens(self) -> int:
        total = 0
        for task_id, script in self._scripts.items():
            used = self._cursors.get(task_id, 0)
            total += sum(estimate_completion_tokens(content) for content in script[:used])
        return total


@dataclass(frozen=True)
class FakeToolCall:
    name: str
    arguments: dict[str, object] = field(default_factory=dict)


class FakeToolRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, Callable[[dict[str, object]], object]] = {}
        self.call_log: list[FakeToolCall] = []

    def register(self, name: str, handler: Callable[[dict[str, object]], object]) -> None:
        if name in self._handlers:
            raise ValueError(f"duplicate fake tool registration: {name}")
        self._handlers[name] = handler

    @property
    def tool_names(self) -> list[str]:
        return sorted(self._handlers)

    def call(self, call: FakeToolCall) -> dict[str, object]:
        self.call_log.append(call)
        handler = self._handlers.get(call.name)
        if handler is None:
            raise InfrastructureError(f"unknown fake tool: {call.name}")
        result = handler(dict(call.arguments))
        return {"tool": call.name, "result": result}