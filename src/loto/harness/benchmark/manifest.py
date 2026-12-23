"""Strict loading of benchmark profiles and task manifests with SHA-256 binding."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from .contracts import BenchmarkProfile, ProfileId, TaskManifest
from .exceptions import ManifestError
from .hashing import sha256_file


def _read_json(path: Path) -> dict[str, object]:
    if not path.exists():
        raise ManifestError(f"file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ManifestError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ManifestError(f"top-level JSON value must be an object: {path}")
    return payload


def load_profile(path: Path, *, expected_sha256: str | None = None) -> tuple[BenchmarkProfile, str]:
    resolved = path.resolve()
    digest = sha256_file(resolved)
    if expected_sha256 is not None and digest != expected_sha256:
        raise ManifestError(
            f"profile hash mismatch for {resolved}: expected {expected_sha256}, got {digest}"
        )
    payload = _read_json(resolved)
    try:
        profile = BenchmarkProfile.model_validate(payload)
    except ValidationError as exc:
        raise ManifestError(f"profile validation failed for {resolved}: {exc}") from exc
    return profile, digest


def load_task_manifest(
    path: Path,
    *,
    profile_id: ProfileId,
    expected_sha256: str | None = None,
) -> tuple[TaskManifest, str]:
    resolved = path.resolve()
    digest = sha256_file(resolved)
    if expected_sha256 is not None and digest != expected_sha256:
        raise ManifestError(
            f"task manifest hash mismatch for {resolved}: "
            f"expected {expected_sha256}, got {digest}"
        )
    payload = _read_json(resolved)
    try:
        manifest = TaskManifest.model_validate(payload)
    except ValidationError as exc:
        raise ManifestError(f"task manifest validation failed for {resolved}: {exc}") from exc
    if manifest.profile_id is not profile_id:
        raise ManifestError(
            f"task manifest targets profile {manifest.profile_id!s}, expected {profile_id!s}"
        )
    return manifest, digest


def resolve_manifest_path(profile: BenchmarkProfile, search_root: Path) -> Path:
    candidate = Path(profile.task_manifest_path)
    if candidate.is_absolute():
        return candidate
    for base in (search_root, search_root / "configs" / "harness" / "benchmark"):
        joined = base / candidate
        if joined.exists():
            return joined
    return search_root / candidate