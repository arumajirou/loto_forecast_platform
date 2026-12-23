"""SHA-256 helpers and SHA256SUMS generation for benchmark artifacts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .contracts import SHA256_PATTERN


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def sha256_text(content: str) -> str:
    return sha256_bytes(content.encode("utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def sha256_json(value: Any) -> str:
    return sha256_bytes(canonical_json_bytes(value))


def is_valid_sha256(value: str) -> bool:
    return bool(SHA256_PATTERN.match(value))


def build_sha256sums(output_dir: Path, files: list[Path]) -> str:
    lines: list[str] = []
    for path in sorted(files, key=lambda item: item.name):
        if not path.exists() or path.name == "SHA256SUMS":
            continue
        lines.append(f"{sha256_file(path)}  {path.name}")
    return "\n".join(lines) + ("\n" if lines else "")


def write_sha256sums(output_dir: Path, files: list[Path]) -> Path:
    content = build_sha256sums(output_dir, files)
    target = output_dir / "SHA256SUMS"
    tmp = output_dir / "SHA256SUMS.tmp"
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(target)
    return target
