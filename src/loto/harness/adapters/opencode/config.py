"""Adapter configuration; reuses existing Harness memory settings conventions."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class OpenCodeAdapterSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str = "loto"
    evidence_root: Path
    memory_database_url: str = "sqlite:///artifacts/harness/memory.sqlite3"
    max_attribute_keys: int = Field(default=32, ge=1)
    max_attribute_value_chars: int = Field(default=512, ge=1)
    opencode_version: str = "2.6.4"
