"""Read-only legacy asset inventory. No deserialization of model binaries."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from loto.registry.artifacts import ArtifactStore

REQUIRED_PROVENANCE = ("dataset_hash", "protocol_hash", "model_revision", "seed", "fold_id")
PARSER_VERSION = "legacy-inventory-v2"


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
    return json.loads(text, object_pairs_hook=_pairs, parse_float=_number, parse_constant=_constant)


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
    invalid_provenance: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def inspect_asset(root: Path, relative: str, *, parse_limit: int = 8 * 1024 * 1024) -> LegacyAsset:
    if type(parse_limit) is not int or parse_limit < 1:
        raise ValueError("invalid parse limit")
    path = _source(root.resolve(strict=True), relative)
    before = path.stat()
    digest = ArtifactStore.sha256(path)
    status = "OPAQUE"
    missing: tuple[str, ...] = REQUIRED_PROVENANCE
    suffix = path.suffix.lower()
    invalid: tuple[str, ...] = ()
    if suffix in {".json", ".jsonl", ".csv", ".parquet", ".pq"}:
        if before.st_size > parse_limit:
            status = "PARSE_LIMIT"
        else:
            with path.open("rb") as stream:
                raw = stream.read(parse_limit + 1)
            if len(raw) > parse_limit or hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("asset changed during inspection")
            status, missing, invalid = _inspect_records(raw, suffix)
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    ):
        raise ValueError("asset changed during inspection")
    return LegacyAsset(
        relative, digest, before.st_size, status, missing, invalid_provenance=invalid
    )


def inventory_batch(
    root: Path,
    paths: tuple[str, ...],
    *,
    completed: tuple[LegacyAsset, ...] = (),
    batch_size: int = 256,
    parse_limit: int = 8 * 1024 * 1024,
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
        for relative in paths[start : start + batch_size]
    )


def duplicate_groups(records: tuple[LegacyAsset, ...]) -> dict[str, tuple[str, ...]]:
    groups: dict[str, list[str]] = {}
    for record in records:
        groups.setdefault(record.sha256, []).append(record.relative_path)
    return {digest: tuple(sorted(paths)) for digest, paths in groups.items() if len(paths) > 1}


def _valid_provenance(key: str, value: Any, *, csv_text: bool) -> bool:
    if key in {"dataset_hash", "protocol_hash", "model_revision"}:
        pattern = r"[0-9a-f]{40}|[0-9a-f]{64}" if key == "model_revision" else r"[0-9a-f]{64}"
        return isinstance(value, str) and re.fullmatch(pattern, value) is not None
    if key == "seed":
        return type(value) is int or (
            csv_text and isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value) is not None
        )
    return isinstance(value, str) and bool(value.strip())


def _inspect_records(raw: bytes, suffix: str) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    missing: set[str] = set()
    invalid: set[str] = set()
    records: Iterator[Any]
    try:
        if suffix in {".parquet", ".pq"}:
            import pyarrow.parquet as pq

            parquet = pq.ParquetFile(io.BytesIO(raw))
            names = parquet.schema_arrow.names
            if len(names) != len(set(names)):
                return "DUPLICATE_COLUMNS", REQUIRED_PROVENANCE, ()
            columns = [key for key in REQUIRED_PROVENANCE if key in names]
            missing.update(set(REQUIRED_PROVENANCE) - set(columns))
            # Refuse excessive decoded metadata sizes before reading batches.
            metadata = parquet.metadata
            decoded_bytes = sum(
                metadata.row_group(i).total_byte_size for i in range(metadata.num_row_groups)
            )
            if metadata.num_rows > 100_000 or decoded_bytes > 64 * 1024 * 1024:
                return "DECODE_LIMIT", REQUIRED_PROVENANCE, ()
            records = (
                row
                for batch in parquet.iter_batches(batch_size=1024, columns=columns)
                for row in batch.to_pylist()
            )
        else:
            text = raw.decode("utf-8-sig")
            if suffix == ".csv":
                reader = csv.DictReader(io.StringIO(text), strict=True)
                names = reader.fieldnames or []
                if len(names) != len(set(names)):
                    return "DUPLICATE_COLUMNS", REQUIRED_PROVENANCE, ()
                records = iter(reader)
            elif suffix == ".jsonl":
                records = (_parse(line) for line in text.splitlines() if line.strip())
            else:
                records = iter([_parse(text)])
        count = 0
        for row in records:
            count += 1
            if not isinstance(row, dict):
                return "UNSUPPORTED_JSON_STRUCTURE", REQUIRED_PROVENANCE, ()
            if None in row:
                return "INVALID_CSV", REQUIRED_PROVENANCE, ()
            for key in REQUIRED_PROVENANCE:
                value = row.get(key)
                if value is None or (isinstance(value, str) and not value.strip()):
                    missing.add(key)
                elif not _valid_provenance(key, value, csv_text=suffix == ".csv"):
                    invalid.add(key)
        if not count:
            return "EMPTY_RECORDS", REQUIRED_PROVENANCE, ()
        return (
            "PARSED",
            tuple(k for k in REQUIRED_PROVENANCE if k in missing),
            tuple(k for k in REQUIRED_PROVENANCE if k in invalid),
        )
    except UnicodeDecodeError:
        return "ENCODING_ERROR", REQUIRED_PROVENANCE, ()
    except DuplicateJSONKey:
        return "DUPLICATE_JSON_KEY", REQUIRED_PROVENANCE, ()
    except NonfiniteJSON:
        return "NONFINITE_JSON", REQUIRED_PROVENANCE, ()
    except csv.Error:
        return "INVALID_CSV", REQUIRED_PROVENANCE, ()
    except ImportError:
        return "PARSER_UNAVAILABLE", REQUIRED_PROVENANCE, ()
    except (ValueError, OSError, RecursionError):
        return (
            "INVALID_PARQUET" if suffix in {".parquet", ".pq"} else "INVALID_JSON",
            REQUIRED_PROVENANCE,
            (),
        )
