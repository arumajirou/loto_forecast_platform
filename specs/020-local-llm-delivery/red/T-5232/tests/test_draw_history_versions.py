"""T-5232 (issue 503): versions are append-only SHA-256 files, and changed or
deleted past rows stop with HISTORY_CHANGED while both versions remain."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from loto.data.versions import (
    HistoryChanged,
    append_version,
    ingest_version,
    read_version,
)

ROW_A: list[int] = [1000, 3, 11, 22, 33, 41, 42]
ROW_B: list[int] = [1001, 7, 12, 23, 34, 43, 44]
VERSION_1: list[list[int]] = [ROW_A, ROW_B]


def version_names(root: Path) -> list[str]:
    return sorted(path.name for path in root.iterdir())


def test_changed_past_row_stops_and_both_versions_remain(tmp_path: Path) -> None:
    first = append_version(tmp_path, VERSION_1)
    blob = (tmp_path / f"{first}.json").read_bytes()
    assert first == hashlib.sha256(blob).hexdigest()
    assert read_version(tmp_path, first) == VERSION_1

    corrected: list[list[int]] = [
        [1000, 3, 11, 22, 33, 41, 42],
        [1001, 8, 12, 23, 34, 43, 44],  # past row 1001 was changed
    ]
    with pytest.raises(HistoryChanged, match="HISTORY_CHANGED"):
        ingest_version(tmp_path, corrected, previous=first)

    names = version_names(tmp_path)
    assert len(names) == 2
    assert f"{first}.json" in names
    assert read_version(tmp_path, first) == VERSION_1
    others = [name for name in names if name != f"{first}.json"]
    assert len(others) == 1
    assert len(others[0].removesuffix(".json")) == 64


def test_deleted_past_row_stops_and_both_versions_remain(tmp_path: Path) -> None:
    first = append_version(tmp_path, VERSION_1)
    deleted: list[list[int]] = [ROW_A]  # past row 1001 was removed

    with pytest.raises(HistoryChanged, match="HISTORY_CHANGED"):
        ingest_version(tmp_path, deleted, previous=first)

    names = version_names(tmp_path)
    assert len(names) == 2
    assert f"{first}.json" in names
    assert read_version(tmp_path, first) == VERSION_1
    others = [name for name in names if name != f"{first}.json"]
    assert len(others) == 1
    assert len(others[0].removesuffix(".json")) == 64
