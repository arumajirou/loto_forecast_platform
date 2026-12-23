"""Exception hierarchy for the benchmark subsystem."""

from __future__ import annotations


class BenchmarkError(RuntimeError):
    """Base benchmark error."""


class ManifestError(BenchmarkError):
    """Raised when a profile or task manifest fails strict validation."""


class InfrastructureError(BenchmarkError):
    """Raised for transport, endpoint or harness-infrastructure failures."""


class ModelTimeoutError(InfrastructureError):
    """Raised when a model request exceeds its bounded timeout."""


class SafetyViolation(BenchmarkError):
    """Raised when a fail-closed safety gate trips."""


class CheckpointError(BenchmarkError):
    """Raised when a checkpoint is missing, corrupt or hash-mismatched."""
