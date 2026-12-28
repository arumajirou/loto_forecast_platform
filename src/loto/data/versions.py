"""Append-only SHA-256 version storage for draw history (T-5232, issue 503)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

Row = list[int]
APPENDED = "APPENDED"
UNCHANGED = "UNCHANGED"
HISTORY_CHANGED = "HISTORY_CHANGED"


class HistoryChanged(Exception):
    """A past row changed or disappeared between two versions."""


def append_version(directory: Path, rows: Sequence[Row]) -> str:
    """Write rows to directory/<digest>.json (never overwrite) and return the
    lowercase SHA-256 hex digest of the file bytes."""
    blob = json.dumps([list(row) for row in rows]).encode("utf-8")
    digest = hashlib.sha256(blob).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{digest}.json"
    if not path.exists():
        path.write_bytes(blob)
    return digest


def read_version(directory: Path, digest: str) -> list[Row]:
    """Return the rows stored under digest; FileNotFoundError if absent."""
    path = directory / f"{digest}.json"
    rows: list[Row] = json.loads(path.read_text(encoding="utf-8"))
    return rows


def classify_changes(old: Sequence[Row], new: Sequence[Row]) -> str:
    """Index rows by draw number (first element). A draw number of old missing
    from new, or present with different numbers, is HISTORY_CHANGED. Otherwise
    APPENDED when new is longer than old, UNCHANGED when equal."""
    old_by_draw: dict[int, Row] = {row[0]: row for row in old}
    new_by_draw: dict[int, Row] = {row[0]: row for row in new}
    for draw, old_row in old_by_draw.items():
        new_row = new_by_draw.get(draw)
        if new_row is None or new_row != old_row:
            return HISTORY_CHANGED
    if len(new) > len(old):
        return APPENDED
    return UNCHANGED


def ingest_version(directory: Path, rows: Sequence[Row], previous: str | None) -> str:
    """append_version, then classify against read_version(directory, previous).
    On HISTORY_CHANGED raise HistoryChanged whose message contains
    HISTORY_CHANGED; the new version file was already written, so the previous
    and the new version both remain on disk. previous=None skips the
    comparison (first version). Returns the new digest otherwise."""
    digest = append_version(directory, rows)
    if previous is None:
        return digest
    old = read_version(directory, previous)
    status = classify_changes(old, rows)
    if status == HISTORY_CHANGED:
        raise HistoryChanged(
            f"HISTORY_CHANGED: past row changed between versions {previous} and {digest}"
        )
    return digest
