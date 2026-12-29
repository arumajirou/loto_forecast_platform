"""T-5241 (issue 504): verify_weights checks the manifest before any loader runs."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from loto.models.weight_manifest import verify_weights

MODEL_ID = "acme/forecast-model"
REVISION = "a" * 40
LOADER_RESULT = "loaded"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(files: dict[str, str]) -> dict[str, Any]:
    return {"model_id": MODEL_ID, "revision": REVISION, "files": files}


def _snapshot(tmp_path: Path, name: str, files: dict[str, bytes]) -> Path:
    root = tmp_path / name
    root.mkdir()
    for file_name, data in files.items():
        (root / file_name).write_bytes(data)
    return root


class _RecordingLoader:
    def __init__(self) -> None:
        self.calls: list[Path] = []

    def __call__(self, snapshot: Path) -> str:
        self.calls.append(snapshot)
        return LOADER_RESULT


def test_changed_byte_fails_before_loader_runs(tmp_path: Path) -> None:
    root = _snapshot(tmp_path, "changed", {"model.safetensors": b"weights"})
    manifest = _manifest({"model.safetensors": _sha256(b"weights")})
    loader = _RecordingLoader()
    (root / "model.safetensors").write_bytes(b"weightx")
    with pytest.raises(ValueError, match="sha256"):
        verify_weights(root, manifest, loader)
    assert loader.calls == []


def test_other_revision_fails_before_loader_runs(tmp_path: Path) -> None:
    root = _snapshot(tmp_path, "revision", {"model.safetensors": b"weights"})
    manifest = _manifest({"model.safetensors": _sha256(b"weights")})
    manifest["revision"] = "main"
    loader = _RecordingLoader()
    with pytest.raises(ValueError, match="revision"):
        verify_weights(root, manifest, loader)
    assert loader.calls == []


def test_unknown_file_fails_before_loader_runs(tmp_path: Path) -> None:
    root = _snapshot(tmp_path, "unknown", {"model.safetensors": b"weights", "extra.bin": b"x"})
    manifest = _manifest({"model.safetensors": _sha256(b"weights")})
    loader = _RecordingLoader()
    with pytest.raises(ValueError, match="unknown file"):
        verify_weights(root, manifest, loader)
    assert loader.calls == []


def test_missing_model_id_fails(tmp_path: Path) -> None:
    root = _snapshot(tmp_path, "model-id", {"model.safetensors": b"weights"})
    manifest = _manifest({"model.safetensors": _sha256(b"weights")})
    manifest["model_id"] = ""
    loader = _RecordingLoader()
    with pytest.raises(ValueError, match="model_id"):
        verify_weights(root, manifest, loader)
    assert loader.calls == []


def test_valid_snapshot_calls_loader(tmp_path: Path) -> None:
    root = _snapshot(tmp_path, "valid", {"model.safetensors": b"weights"})
    manifest = _manifest({"model.safetensors": _sha256(b"weights")})
    loader = _RecordingLoader()
    assert verify_weights(root, manifest, loader) == LOADER_RESULT
    assert loader.calls == [root]


def test_only_safetensors_is_allowed_when_it_exists(tmp_path: Path) -> None:
    root = _snapshot(tmp_path, "mixed", {"model.safetensors": b"weights", "model.bin": b"other"})
    manifest = _manifest(
        {
            "model.safetensors": _sha256(b"weights"),
            "model.bin": _sha256(b"other"),
        }
    )
    loader = _RecordingLoader()
    with pytest.raises(ValueError, match="safetensors"):
        verify_weights(root, manifest, loader)
    assert loader.calls == []

    bin_root = _snapshot(tmp_path, "bin-only", {"model.bin": b"other"})
    bin_loader = _RecordingLoader()
    assert verify_weights(bin_root, _manifest({"model.bin": _sha256(b"other")}), bin_loader) == (
        LOADER_RESULT
    )
    assert bin_loader.calls == [bin_root]
