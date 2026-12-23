"""Atomic checkpoint write/load with SHA-256 envelope binding.

A checkpoint is only resumable when the run id matches and the payload hash
matches the envelope hash. Corruption or tampering fails closed with
``CheckpointError``.
"""

from __future__ import annotations

import json
from pathlib import Path

from .atomic_io import atomic_write_json
from .exceptions import CheckpointError
from .hashing import sha256_json

CHECKPOINT_FILENAME = "checkpoint.json"


def checkpoint_path(output_dir: Path) -> Path:
    return output_dir / CHECKPOINT_FILENAME


def write_checkpoint(output_dir: Path, run_id: str, state: dict[str, object]) -> Path:
    payload: dict[str, object] = {"run_id": run_id, "state": state}
    envelope = {
        "run_id": run_id,
        "payload_sha256": sha256_json(payload),
        "payload": payload,
    }
    return atomic_write_json(checkpoint_path(output_dir), envelope)


def load_checkpoint(output_dir: Path, expected_run_id: str) -> dict[str, object]:
    path = checkpoint_path(output_dir)
    if not path.exists():
        raise CheckpointError(f"checkpoint not found: {path}")
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CheckpointError(f"checkpoint is corrupt: {exc}") from exc
    if not isinstance(envelope, dict):
        raise CheckpointError("checkpoint envelope is not an object")
    if envelope.get("run_id") != expected_run_id:
        raise CheckpointError(
            f"checkpoint run id mismatch: {envelope.get('run_id')!r} != {expected_run_id!r}"
        )
    payload = envelope.get("payload")
    recorded_hash = envelope.get("payload_sha256")
    if not isinstance(payload, dict) or not isinstance(recorded_hash, str):
        raise CheckpointError("checkpoint envelope is missing payload or hash")
    if sha256_json(payload) != recorded_hash:
        raise CheckpointError("checkpoint payload hash mismatch (evidence tampering)")
    state = payload.get("state")
    if not isinstance(state, dict):
        raise CheckpointError("checkpoint payload is missing state")
    return dict(state)


def clear_checkpoint(output_dir: Path) -> None:
    path = checkpoint_path(output_dir)
    if path.exists():
        path.unlink()
