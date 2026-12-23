"""Local-only checkpoint persistence for the read-only legacy inventory.

The caller must provide a private, single-writer output directory and retain
the returned digest independently. Checkpoints contain private path names.
"""

from __future__ import annotations

import os
from pathlib import Path

from loto.basicts_campaign.provenance import (
    atomic_write_bytes,
    canonical_json_bytes,
    sha256_bytes,
)
from loto.registry.legacy_inventory import (
    PARSER_VERSION,
    LegacyAsset,
    _parse,
    inventory_batch,
)


def _location(root: Path, checkpoint: Path) -> Path:
    source = root.resolve(strict=True)
    target = checkpoint.absolute()
    if any(p.is_symlink() for p in (target, *target.parents)):
        raise ValueError("checkpoint path contains symlink")
    if target.resolve().is_relative_to(source):
        raise ValueError("checkpoint must be outside source root")
    if not target.parent.is_dir():
        raise ValueError("private checkpoint directory must already exist")
    return target


def _manifest(root: Path, paths: tuple[str, ...], parse_limit: int) -> dict:
    return {
        "schema_version": 1,
        "parser_version": PARSER_VERSION,
        "source_root": str(root.resolve(strict=True)),
        "paths": list(paths),
        "parse_limit": parse_limit,
    }


def advance_inventory(
    root: Path,
    paths: tuple[str, ...],
    checkpoint: Path,
    *,
    expected_digest: str | None = None,
    batch_size: int = 256,
    parse_limit: int = 8 * 1024 * 1024,
) -> tuple[tuple[LegacyAsset, ...], str]:
    """Advance one batch, verifying the previous checkpoint and source records."""
    target = _location(root, checkpoint)
    manifest = _manifest(root, paths, parse_limit)
    completed: tuple[LegacyAsset, ...] = ()
    if target.exists():
        if not target.is_file() or expected_digest is None:
            raise ValueError("existing checkpoint requires trusted digest")
        with target.open("rb") as stream:
            raw = stream.read(128 * 1024 * 1024 + 1)
        if len(raw) > 128 * 1024 * 1024 or sha256_bytes(raw) != expected_digest:
            raise ValueError("checkpoint digest or size mismatch")
        payload = _parse(raw.decode("utf-8"))
        if payload["manifest"] != manifest:
            raise ValueError("checkpoint manifest mismatch")
        completed = tuple(
            LegacyAsset(
                **(
                    record
                    | {
                        "missing_provenance": tuple(record["missing_provenance"]),
                        "invalid_provenance": tuple(record["invalid_provenance"]),
                    }
                )
            )
            for record in payload["records"]
        )
        if type(payload["cursor"]) is not int or payload["cursor"] != len(completed):
            raise ValueError("checkpoint cursor mismatch")
    elif expected_digest is not None:
        raise ValueError("expected checkpoint missing")

    records = inventory_batch(
        root,
        paths,
        completed=completed,
        batch_size=batch_size,
        parse_limit=parse_limit,
    )
    raw = (
        canonical_json_bytes(
            {
                "manifest": manifest,
                "cursor": len(records),
                "records": [record.to_dict() for record in records],
            }
        )
        + b"\n"
    )
    if len(raw) > 128 * 1024 * 1024:
        raise ValueError("checkpoint size limit exceeded")
    atomic_write_bytes(target, raw)
    # Linux directory sync makes the rename durable on supported filesystems.
    descriptor = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return records, sha256_bytes(raw)
