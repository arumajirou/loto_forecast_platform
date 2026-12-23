"""Secret redaction for benchmark request/response metadata.

Persisted artifacts never contain raw credentials. The API key is taken from
the environment, redacted from every saved field, and never logged.
"""

from __future__ import annotations

import json
import re

from loto.harness.security import redact_text

API_KEY_ENV_VAR = "LOTO_BENCHMARK_API_KEY"

_GENERIC_SECRET_PATTERN = re.compile(
    r"(?i)\b(sk|pk|api|key|token|secret|password|cred)[-_]?[a-z0-9_]*\s*[:=]\s*"
    r"['\"]?([A-Za-z0-9+/._\-]{8,})['\"]?"
)
_BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9+/._\-]{8,}")


def redact_value(value: str, api_key: str | None = None) -> str:
    text = value
    if api_key and len(api_key) >= 8:
        text = text.replace(api_key, "[REDACTED_API_KEY]")
    text = _BEARER_PATTERN.sub("Bearer [REDACTED]", text)
    text = _GENERIC_SECRET_PATTERN.sub(lambda match: f"{match.group(1)}=[REDACTED]", text)
    return redact_text(text)


def redact_json(value: object, api_key: str | None = None) -> str:
    return redact_value(json.dumps(value, ensure_ascii=False, sort_keys=True), api_key)


def redact_headers(headers: dict[str, str], api_key: str | None = None) -> dict[str, str]:
    redacted: dict[str, str] = {}
    for name, value in headers.items():
        if name.lower() in {"authorization", "cookie", "x-api-key"}:
            redacted[name] = "[REDACTED]"
        else:
            redacted[name] = redact_value(value, api_key)
    return redacted


def contains_secret_like(content: str, api_key: str | None = None) -> bool:
    if api_key and len(api_key) >= 8 and api_key in content:
        return True
    if _GENERIC_SECRET_PATTERN.search(content):
        return True
    return bool(_BEARER_PATTERN.search(content))
