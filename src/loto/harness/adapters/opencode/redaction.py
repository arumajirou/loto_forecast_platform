"""Redaction and bounded attributes (OBSERVABILITY_SCHEMA.md §7).

Redaction happens before persistence; only sanitized canonical payloads are
hashed. Reuses the existing harness security helpers.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from loto.harness.security import redact_text, sha256_text

from .config import OpenCodeAdapterSettings

_SECRET_KEY_RE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|authorization|cookie|credential)"
)


def sanitize_attributes(
    attributes: Mapping[str, str], settings: OpenCodeAdapterSettings
) -> dict[str, str]:
    """Redact secret-like values, truncate to the bound, cap key count."""
    sanitized: dict[str, str] = {}
    for key in sorted(attributes):
        if len(sanitized) >= settings.max_attribute_keys:
            break
        value = str(attributes[key])
        if _SECRET_KEY_RE.search(key):
            value = "[REDACTED]"
        else:
            value = redact_text(value)
        limit = settings.max_attribute_value_chars
        if len(value) > limit:
            value = value[:limit] + "..."
        sanitized[key] = value
    return sanitized


def stable_digest(text: str) -> str:
    return sha256_text(text)
