"""Read-only legacy asset inventory. No deserialization of model binaries."""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from loto.registry.artifacts import ArtifactStore

REQUIRED_PROVENANCE = ("dataset_hash", "protocol_hash", "model_revision", "seed", "fold_id")
PARSER_VERSION = "legacy-inventory-v1"


class DuplicateJSONKey(ValueError):
    pass


class NonfiniteJSON(ValueError):
    pass


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in items:
        if key in out:
            raise DuplicateJSONKey(key)
        out[key] = value
    return out


def _number(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise NonfiniteJSON("nonfinite number")
    return result


def _constant(value: str) -> Any:
    raise NonfiniteJSON(value)


def _parse(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_pairs, parse_float=_number,
                      parse_constant=_constant)


def _source(root: Path, relative: str) -> Path:
    path = Path(relative)
    if not relative or path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError("invalid relative asset path")
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("symlink asset path")
    if not current.is_file():
        raise ValueError("asset must be a regular file")
    return current


@dataclass(frozen=True)
class LegacyAsset:
    relative_path: str
    sha256: str
    size: int
    format_status: str
    missing_provenance: tuple[str, ...]
    parser_version: str = PARSER_VERSION
    status: str = "LEGACY_UNVERIFIED"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def inspect_asset(root: Path, relative: str, *, parse_limit: int = 8 * 1024 * 1024) -> LegacyAsset:
    if type(parse_limit) is not int or parse_limit < 1:
        raise ValueError("invalid parse limit")
    path = _source(root.resolve(strict=True), relative)
    before = path.stat()
    digest = ArtifactStore.sha256(path)
    status = "OPAQUE"
    missing = REQUIRED_PROVENANCE
    suffix = path.suffix.lower()
    if suffix in {".json", ".jsonl"}:
        if before.st_size > parse_limit:
            status = "PARSE_LIMIT"
        else:
            try:
                with path.open("rb") as stream:
                    raw = stream.read(parse_limit + 1)
                if len(raw) > parse_limit:
                    raise ValueError("asset exceeded parse limit during read")
                text = raw.decode("utf-8-sig")
                if suffix == ".jsonl":
                    records = [_parse(line) for line in text.splitlines() if line.strip()]
                else:
                    records = [_parse(text)]
                if not records or any(not isinstance(row, dict) for row in records):
                    status = "UNSUPPORTED_JSON_STRUCTURE"
                else:
                    status = "PARSED"
                    missing = tuple(key for key in REQUIRED_PROVENANCE
                                    if any(row.get(key) is None or row.get(key) == ""
                                           for row in records))
            except UnicodeDecodeError:
                status = "ENCODING_ERROR"
            except DuplicateJSONKey:
                status = "DUPLICATE_JSON_KEY"
            except NonfiniteJSON:
                status = "NONFINITE_JSON"
            except (json.JSONDecodeError, RecursionError):
                status = "INVALID_JSON"
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns
    ):
        raise ValueError("asset changed during inspection")
    return LegacyAsset(relative, digest, before.st_size, status, missing)


def inventory_batch(
    root: Path, paths: tuple[str, ...], *, completed: tuple[LegacyAsset, ...] = (),
    batch_size: int = 256, parse_limit: int = 8 * 1024 * 1024,
) -> tuple[LegacyAsset, ...]:
    """Return a bounded batch plus verified prior records; caller persists cursor."""
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError("invalid batch size")
    if len(set(paths)) != len(paths) or len(completed) > len(paths):
        raise ValueError("invalid inventory manifest")
    for index, record in enumerate(completed):
        if record.relative_path != paths[index]:
            raise ValueError("inventory cursor mismatch")
        if inspect_asset(root, paths[index], parse_limit=parse_limit) != record:
            raise ValueError("previous inventory asset changed")
    start = len(completed)
    return completed + tuple(
        inspect_asset(root, relative, parse_limit=parse_limit)
        for relative in paths[start:start + batch_size]
    )


def duplicate_groups(records: tuple[LegacyAsset, ...]) -> dict[str, tuple[str, ...]]:
    groups: dict[str, list[str]] = {}
    for record in records:
        groups.setdefault(record.sha256, []).append(record.relative_path)
    return {digest: tuple(sorted(paths)) for digest, paths in groups.items() if len(paths) > 1}
