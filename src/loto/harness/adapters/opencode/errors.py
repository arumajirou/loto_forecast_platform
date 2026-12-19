"""OpenCode adapter errors (fail-closed: never simulate success)."""

from __future__ import annotations

from loto.harness.errors import HarnessError


class NormalizationError(HarnessError):
    """Raised when a raw OpenCode event cannot be normalized safely."""


class CorrelationError(HarnessError):
    """Raised on identity collisions or mismatched run/task relationships."""


class IngestionError(HarnessError):
    """Raised when durable evidence persistence fails closed."""
