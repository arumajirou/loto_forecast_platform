"""OPC-01: capability matrix must reflect verified OpenCode v2.6.4 hooks."""

from __future__ import annotations

from loto.harness.adapters.opencode.capabilities import (
    CAPABILITY_MATRIX,
    HookSupport,
    detect_capabilities,
)

VERIFIED_V2_HOOKS = {
    "tool.execute.before",
    "tool.execute.after",
    "shell.create.before",
    "session.prompt",
    "session.context",
    "session.compaction",
    "session.generate",
    "session.title",
    "session.retry",
    "session.http.request",
    "session.http.response",
    "permission.evaluate",
    "event.subscribe",
}


def test_matrix_only_marks_verified_hooks_supported() -> None:
    detected = detect_capabilities(VERIFIED_V2_HOOKS)
    for capability, entry in CAPABILITY_MATRIX.items():
        if entry.requires and entry.requires <= VERIFIED_V2_HOOKS:
            assert detected[capability].support is HookSupport.SUPPORTED, capability
        else:
            assert detected[capability].support is HookSupport.UNAVAILABLE, capability


def test_unsupported_shell_after_is_not_simulated() -> None:
    detected = detect_capabilities(set())
    assert detected["shell.after"].support is HookSupport.UNAVAILABLE
    assert detected["tool.before"].support is HookSupport.UNAVAILABLE
    assert detected["tool.after"].support is HookSupport.UNAVAILABLE
    assert detected["permission.evaluate"].support is HookSupport.UNAVAILABLE
    assert detected["session.lifecycle"].support is HookSupport.UNAVAILABLE


def test_partial_hook_set_marks_only_covered_capabilities() -> None:
    detected = detect_capabilities({"tool.execute.before", "permission.evaluate"})
    assert detected["tool.before"].support is HookSupport.SUPPORTED
    assert detected["tool.after"].support is HookSupport.UNAVAILABLE
    assert detected["permission.evaluate"].support is HookSupport.SUPPORTED


def test_shell_lifecycle_requires_independent_hook() -> None:
    # Tool hooks must not be assumed to cover shell execution.
    entry = CAPABILITY_MATRIX["shell.before"]
    assert any("shell" in req for req in entry.requires)
    detected = detect_capabilities({"tool.execute.before", "tool.execute.after"})
    assert detected["shell.before"].support is HookSupport.UNAVAILABLE
