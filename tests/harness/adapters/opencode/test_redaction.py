"""OPC-02: redaction and bounded attributes (OBSERVABILITY_SCHEMA.md §7)."""

from __future__ import annotations

from pathlib import Path

from loto.harness.adapters.opencode.config import OpenCodeAdapterSettings
from loto.harness.adapters.opencode.redaction import (
    sanitize_attributes,
    stable_digest,
)


def _settings(tmp_path: Path, **overrides: object) -> OpenCodeAdapterSettings:
    return OpenCodeAdapterSettings(
        evidence_root=tmp_path / "evidence",
        **overrides,  # type: ignore[arg-type]
    )


def test_secret_like_values_are_redacted(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    out = sanitize_attributes(
        {"api_key": "sk-supersecret", "note": "password=hunter2 ok"}, settings
    )
    assert "sk-supersecret" not in out["api_key"]
    assert "hunter2" not in out["note"]
    assert "[REDACTED]" in out["api_key"]


def test_values_truncated_to_bound(tmp_path: Path) -> None:
    settings = _settings(tmp_path, max_attribute_value_chars=10)
    out = sanitize_attributes({"big": "x" * 100}, settings)
    assert len(out["big"]) <= 10 + 3  # bound + ellipsis allowance


def test_key_count_bounded(tmp_path: Path) -> None:
    settings = _settings(tmp_path, max_attribute_keys=2)
    out = sanitize_attributes({"a": "1", "b": "2", "c": "3"}, settings)
    assert len(out) <= 2
    # deterministic: same input -> same output
    again = sanitize_attributes({"c": "3", "b": "2", "a": "1"}, settings)
    assert out == again


def test_digest_is_sha256_hex() -> None:
    d = stable_digest("hello")
    assert len(d) == 64
    assert all(c in "0123456789abcdef" for c in d)
    assert stable_digest("hello") == d
    assert stable_digest("hello") != stable_digest("hellp")
