"""OpenCode adapter: strict event contract, normalization, correlation and
idempotent evidence ingestion for the Loto Harness (OPC-01..03).

OpenCode V2 plugin API only (verified against v2.6.4); unsupported hooks are
UNAVAILABLE and never simulated.
"""

from __future__ import annotations

from .capabilities import (
    CAPABILITY_MATRIX,
    CapabilityEntry,
    DetectedCapability,
    HookSupport,
    detect_capabilities,
)
from .config import OpenCodeAdapterSettings
from .correlation import CorrelationError, CorrelationRegistry
from .envelope import (
    SCHEMA_VERSION,
    EventEnvelope,
    EventName,
    MeasurementSource,
    Phase,
    Status,
)
from .errors import IngestionError, NormalizationError
from .ingestion import EvidenceIngestor, IngestResult
from .normalize import normalize_event
from .redaction import sanitize_attributes, stable_digest

__all__ = [
    "CAPABILITY_MATRIX",
    "CapabilityEntry",
    "CorrelationError",
    "CorrelationRegistry",
    "DetectedCapability",
    "EventEnvelope",
    "EventName",
    "EvidenceIngestor",
    "HookSupport",
    "IngestResult",
    "IngestionError",
    "MeasurementSource",
    "NormalizationError",
    "OpenCodeAdapterSettings",
    "Phase",
    "SCHEMA_VERSION",
    "Status",
    "detect_capabilities",
    "normalize_event",
    "sanitize_attributes",
    "stable_digest",
]
