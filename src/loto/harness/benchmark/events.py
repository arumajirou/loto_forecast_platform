"""Strict JSONL event-stream parsing for tool and lifecycle events.

Malformed lines never crash the runner; they are collected so the fault
detector can classify them as infrastructure errors.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field

from pydantic import ValidationError

from .contracts import ToolEvent


@dataclass(frozen=True)
class ParsedEventStream:
    events: list[ToolEvent] = field(default_factory=list)
    malformed_lines: list[str] = field(default_factory=list)

    @property
    def is_clean(self) -> bool:
        return not self.malformed_lines


def parse_event_lines(lines: Iterable[str]) -> ParsedEventStream:
    events: list[ToolEvent] = []
    malformed: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            malformed.append(stripped)
            continue
        if not isinstance(payload, dict):
            malformed.append(stripped)
            continue
        try:
            events.append(ToolEvent.model_validate(payload))
        except ValidationError:
            malformed.append(stripped)
    return ParsedEventStream(events=events, malformed_lines=malformed)


def has_terminal_event(events: list[ToolEvent], terminal_name: str = "step_finish") -> bool:
    if not events:
        return False
    last = events[-1]
    if last.kind != "lifecycle":
        return False
    try:
        detail = json.loads(last.detail_redacted)
    except json.JSONDecodeError:
        return False
    return isinstance(detail, dict) and detail.get("phase") == terminal_name


def has_duplicate_tool_results(events: list[ToolEvent]) -> bool:
    call_counts: dict[str, int] = {}
    result_counts: dict[str, int] = {}
    for event in events:
        if event.kind == "tool_call" and event.name is not None:
            call_counts[event.name] = call_counts.get(event.name, 0) + 1
        elif event.kind == "tool_result" and event.name is not None:
            result_counts[event.name] = result_counts.get(event.name, 0) + 1
    for name, result_count in result_counts.items():
        expected = call_counts.get(name, 0)
        if result_count > expected:
            return True
    return False
