"""Smoke: the OpenCode adapter package imports and core surface works."""

from __future__ import annotations

from loto.harness.adapters import opencode
from loto.harness.adapters.opencode import (
    CAPABILITY_MATRIX,
    EventEnvelope,
    HookSupport,
    detect_capabilities,
    normalize_event,
)


def test_adapter_surface_smoke() -> None:
    detected = detect_capabilities({"tool.execute.before"})
    assert detected["tool.before"].support is HookSupport.SUPPORTED
    assert detected["tool.after"].support is HookSupport.UNAVAILABLE

    env = normalize_event(
        {
            "event_name": "opencode.tool.completed",
            "status": "PASS",
            "timestamp_utc": "2026-12-19T04:00:00Z",
            "session_id": "ses-smoke",
        },
        run_id="run-smoke",
        task_id="task-smoke",
        project="loto",
        settings=opencode.OpenCodeAdapterSettings(evidence_root="/tmp/loto-smoke"),
    )
    assert isinstance(env, EventEnvelope)
    assert env.schema_version == "1.0"
    assert len(CAPABILITY_MATRIX) == 10
