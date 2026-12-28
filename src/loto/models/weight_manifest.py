from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")

_HEX_40_RE = re.compile(r"[0-9a-f]{40}")
_WEIGHT_SUFFIXES = (".safetensors", ".bin", ".ckpt", ".pt", ".pth", ".pkl")


def verify_weights(
    snapshot: Path,
    manifest: Mapping[str, Any],
    loader: Callable[[Path], T] | None = None,
) -> T | None:
    model_id = manifest.get("model_id", "")
    if not isinstance(model_id, str) or not model_id:
        raise ValueError("model_id must be a non-empty string")

    revision = manifest.get("revision", "")
    if not isinstance(revision, str) or not _HEX_40_RE.fullmatch(revision):
        raise ValueError("revision must be a full 40-character lowercase hexadecimal commit id")

    expected_model_id = manifest.get("expected_model_id")
    if expected_model_id is not None and expected_model_id != model_id:
        raise ValueError(
            f"expected_model_id mismatch: expected {expected_model_id!r}, got {model_id!r}"
        )

    expected_revision = manifest.get("expected_revision")
    if expected_revision is not None and expected_revision != revision:
        raise ValueError(
            f"expected_revision mismatch: expected {expected_revision!r}, got {revision!r}"
        )

    files: Mapping[str, str] = manifest.get("files", {})
    snapshot_files: set[str] = set()
    for root, _dirs, filenames in os.walk(snapshot, followlinks=True):
        root_path = Path(root)
        for name in filenames:
            snapshot_files.add(root_path.joinpath(name).relative_to(snapshot).as_posix())

    for file_name in snapshot_files:
        if file_name not in files:
            raise ValueError(f"unknown file: {file_name}")

    for file_name in files:
        if file_name not in snapshot_files:
            raise ValueError(f"missing file: {file_name}")

    for file_name, expected in files.items():
        actual = hashlib.sha256((snapshot / file_name).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"sha256 mismatch for {file_name}")

    has_safetensors = any(f.endswith(".safetensors") for f in snapshot_files)
    if has_safetensors:
        for f in snapshot_files:
            if f.endswith(_WEIGHT_SUFFIXES) and not f.endswith(".safetensors"):
                raise ValueError(f"safetensors required but found non-safetensors file: {f}")

    if loader is None:
        return None
    return loader(snapshot)
