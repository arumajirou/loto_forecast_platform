"""Normalize raw OpenCode plugin events into strict envelopes (OPC-02).

Fail-closed rules:
- unknown raw fields are rejected (extra=forbid);
- token counts, exit codes and git state are never fabricated;
- measurement_source defaults to "unavailable" unless the source provides one;
- event_id is deterministic for replayable events when the producer omits it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from .config import OpenCodeAdapterSettings
from .envelope import SCHEMA_VERSION, EventEnvelope, EventName
from .errors import NormalizationError
from .redaction import sanitize_attributes, stable_digest

# Raw producer keys accepted from the OpenCode plugin (harness-injected
# identity fields run_id/task_id/project are passed separately).
_RAW_KEYS = frozenset(
    {
        "event_id",
        "timestamp_utc",
        "event_name",
        "status",
        "session_id",
        "parent_task_id",
        "agent_id",
        "model_id",
        "model_revision",
        "trace_id",
        "span_id",
        "phase",
        "tool_name",
        "tool_arguments_hash",
        "tool_result_hash",
        "duration_ms",
        "input_tokens",
        "output_tokens",
        "context_usage_tokens",
        "measurement_source",
        "measurement_confidence",
        "exit_code",
        "retry_count",
        "git_head_before",
        "git_head_after",
        "evidence_refs",
        "attributes",
    }
)


def _deterministic_event_id(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        {
            "run_id": payload.get("run_id"),
            "task_id": payload.get("task_id"),
            "session_id": payload.get("session_id", ""),
            "event_name": payload.get("event_name"),
            "timestamp_utc": payload.get("timestamp_utc"),
            "tool_name": payload.get("tool_name"),
            "exit_code": payload.get("exit_code"),
            "duration_ms": payload.get("duration_ms"),
            "attributes": sorted(payload.get("attributes", {}).items()),
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return "opencode-" + stable_digest(canonical)[:32]


def normalize_event(
    raw: Mapping[str, Any],
    *,
    run_id: str,
    task_id: str,
    project: str,
    settings: OpenCodeAdapterSettings,
) -> EventEnvelope:
    if not project:
        raise NormalizationError("project identity is required")
    unknown = set(raw) - _RAW_KEYS
    if unknown:
        raise NormalizationError(f"unknown raw fields: {sorted(unknown)}")
    if "event_name" not in raw:
        raise NormalizationError("event_name is required")
    try:
        EventName(raw["event_name"])
    except ValueError as exc:
        raise NormalizationError(f"unknown event_name: {raw['event_name']!r}") from exc

    payload: dict[str, Any] = {key: raw[key] for key in _RAW_KEYS if key in raw}
    payload["schema_version"] = SCHEMA_VERSION
    payload["run_id"] = run_id
    payload["task_id"] = task_id
    event_name = EventName(payload["event_name"])
    session_id = payload.get("session_id", "")
    if event_name.value.startswith("opencode.") and not session_id:
        raise NormalizationError("opencode.* events require session_id")
    if "attributes" in payload:
        payload["attributes"] = sanitize_attributes(
            payload["attributes"],
            settings,  # type: ignore[arg-type]
        )
    if not payload.get("event_id"):
        payload["event_id"] = _deterministic_event_id(payload)
    try:
        return EventEnvelope.model_validate(payload)
    except ValidationError as exc:
        raise NormalizationError(f"envelope validation failed: {exc}") from exc
