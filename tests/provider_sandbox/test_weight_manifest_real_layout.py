"""T-5244 (issue 504): verify_weights accepts config files beside safetensors,
walks sub-folders by relative POSIX path, and compares against expected ids.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from loto.models.weight_manifest import verify_weights

MODEL_ID = "acme/forecast-model"
OTHER_MODEL_ID = "acme/other-model"
REVISION = "0123456789abcdef0123456789abcdef01234567"
OTHER_REVISION = "fedcba9876543210fedcba9876543210fedcba98"
WEIGHTS = b"fake-safetensors-payload"
LOADER_RESULT = "loaded"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(files: dict[str, str], **extra: Any) -> dict[str, Any]:
    manifest: dict[str, Any] = {"model_id": MODEL_ID, "revision": REVISION, "files": files}
    manifest.update(extra)
    return manifest


def _write(root: Path, name: str, data: bytes) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


class _RecordingLoader:
    def __init__(self) -> None:
        self.calls: list[Path] = []

    def __call__(self, snapshot: Path) -> str:
        self.calls.append(snapshot)
        return LOADER_RESULT


@pytest.mark.parametrize("config_name", ["config.json", "model-config.yaml"])
def test_config_file_beside_safetensors_passes_and_calls_loader_once(
    tmp_path: Path, config_name: str
) -> None:
    config = b'{"model_type": "demo"}'
    _write(tmp_path, "model.safetensors", WEIGHTS)
    _write(tmp_path, config_name, config)
    manifest = _manifest({"model.safetensors": _sha256(WEIGHTS), config_name: _sha256(config)})
    loader = _RecordingLoader()
    assert verify_weights(tmp_path, manifest, loader) == LOADER_RESULT
    assert loader.calls == [tmp_path]


@pytest.mark.parametrize(
    "weight_name", ["model.bin", "model.ckpt", "model.pt", "model.pth", "model.pkl"]
)
def test_listed_non_safetensors_weight_still_raises(tmp_path: Path, weight_name: str) -> None:
    _write(tmp_path, "model.safetensors", WEIGHTS)
    _write(tmp_path, weight_name, b"legacy-weights")
    manifest = _manifest(
        {"model.safetensors": _sha256(WEIGHTS), weight_name: _sha256(b"legacy-weights")}
    )
    loader = _RecordingLoader()
    with pytest.raises(ValueError, match="safetensors"):
        verify_weights(tmp_path, manifest, loader)
    assert loader.calls == []


def test_unlisted_subfolder_file_raises_unknown_file(tmp_path: Path) -> None:
    _write(tmp_path, "model.safetensors", WEIGHTS)
    _write(tmp_path, "sub/extra.py", b"print('extra')")
    manifest = _manifest({"model.safetensors": _sha256(WEIGHTS)})
    loader = _RecordingLoader()
    with pytest.raises(ValueError, match="unknown file"):
        verify_weights(tmp_path, manifest, loader)
    assert loader.calls == []


def test_listed_subfolder_safetensors_with_wrong_hash_raises(tmp_path: Path) -> None:
    _write(tmp_path, "model.safetensors", WEIGHTS)
    _write(tmp_path, "sub/part.safetensors", b"part-weights")
    manifest = _manifest(
        {"model.safetensors": _sha256(WEIGHTS), "sub/part.safetensors": _sha256(b"other-bytes")}
    )
    loader = _RecordingLoader()
    with pytest.raises(ValueError, match="sha256"):
        verify_weights(tmp_path, manifest, loader)
    assert loader.calls == []


def test_listed_subfolder_safetensors_with_right_hash_calls_loader(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "model.safetensors", WEIGHTS)
    _write(tmp_path, "sub/part.safetensors", b"part-weights")
    manifest = _manifest(
        {
            "model.safetensors": _sha256(WEIGHTS),
            "sub/part.safetensors": _sha256(b"part-weights"),
        }
    )
    loader = _RecordingLoader()
    assert verify_weights(tmp_path, manifest, loader) == LOADER_RESULT
    assert loader.calls == [tmp_path]


def test_expected_revision_mismatch_raises_before_loader(tmp_path: Path) -> None:
    _write(tmp_path, "model.safetensors", WEIGHTS)
    manifest = _manifest(
        {"model.safetensors": _sha256(WEIGHTS)},
        expected_revision=OTHER_REVISION,
        expected_model_id=MODEL_ID,
    )
    loader = _RecordingLoader()
    with pytest.raises(ValueError, match="revision"):
        verify_weights(tmp_path, manifest, loader)
    assert loader.calls == []


def test_expected_model_id_mismatch_raises_before_loader(tmp_path: Path) -> None:
    _write(tmp_path, "model.safetensors", WEIGHTS)
    manifest = _manifest(
        {"model.safetensors": _sha256(WEIGHTS)},
        expected_revision=REVISION,
        expected_model_id=OTHER_MODEL_ID,
    )
    loader = _RecordingLoader()
    with pytest.raises(ValueError, match="model_id"):
        verify_weights(tmp_path, manifest, loader)
    assert loader.calls == []
