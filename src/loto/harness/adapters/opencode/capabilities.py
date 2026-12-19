"""Feature-detection capability matrix for the OpenCode V2 plugin API.

Verified against installed opencode v2.6.4 (docs opencode.ai/docs/build/plugins).
Unsupported capabilities are reported UNAVAILABLE and are never simulated.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class HookSupport(StrEnum):
    SUPPORTED = "SUPPORTED"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class CapabilityEntry:
    requires: frozenset[str]
    note: str = ""


@dataclass(frozen=True)
class DetectedCapability:
    support: HookSupport
    requires: frozenset[str]
    note: str = ""


# V2 hook names only; no V1-style hook map is used.
CAPABILITY_MATRIX: dict[str, CapabilityEntry] = {
    "tool.before": CapabilityEntry(frozenset({"tool.execute.before"})),
    "tool.after": CapabilityEntry(frozenset({"tool.execute.after"})),
    # Tool hooks must not be assumed to cover shell execution; shell
    # lifecycle requires its own independent hook (DETAILED_DESIGN.md §5).
    "shell.before": CapabilityEntry(frozenset({"shell.create.before"})),
    "shell.after": CapabilityEntry(frozenset(), note="no verified V2 shell completion hook"),
    "session.lifecycle": CapabilityEntry(frozenset({"session.prompt"})),
    "message.lifecycle": CapabilityEntry(frozenset({"session.generate"})),
    "context.compaction": CapabilityEntry(frozenset({"session.compaction"})),
    "permission.evaluate": CapabilityEntry(frozenset({"permission.evaluate"})),
    "errors.cancellation": CapabilityEntry(
        frozenset(), note="not verified in v2.6.4 plugin surface"
    ),
    "event.stream": CapabilityEntry(frozenset({"event.subscribe"})),
}


def detect_capabilities(
    hooks_available: set[str] | frozenset[str],
) -> dict[str, DetectedCapability]:
    """Map verified hook availability onto the capability matrix."""
    available = set(hooks_available)
    detected: dict[str, DetectedCapability] = {}
    for capability, entry in CAPABILITY_MATRIX.items():
        supported = bool(entry.requires) and entry.requires <= available
        if supported:
            note = entry.note or f"supported via {sorted(entry.requires)}"
            support = HookSupport.SUPPORTED
        else:
            note = entry.note or f"UNAVAILABLE: requires {sorted(entry.requires)}"
            support = HookSupport.UNAVAILABLE
        detected[capability] = DetectedCapability(support, entry.requires, note)
    return detected
