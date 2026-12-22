#!/usr/bin/env python3
"""Runner for amazon/chronos-3-base, executed inside environments/chronos3-py313.

Spec: specs/006-chronos3-provider/requirements.md REQ-009..REQ-011.
Mirrors scripts/run_chronos_2_provider.py: constants, _sha256, _error,
_validate_snapshot, run_provider, main. torch and chronos are imported only
inside default_pipeline_factory, so the tests run without them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

MODEL_ID = "chronos-3-base"
REPO_ID = "amazon/chronos-3-base"
# Placeholder until T-0606 resolves the reviewed revision SHA.
REVISION = "0000000000000000000000000000000000000000"

WEIGHT_FILENAME = "model.safetensors"
CONFIG_FILENAME = "config.json"

# "" = not pinned yet (T-0606 fills these). A mismatch -> MODEL_WEIGHTS_MISSING.
EXPECTED_WEIGHT_SHA256 = ""
EXPECTED_CONFIG_SHA256 = ""

QUANTILE_LEVELS = [0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
MEDIAN_INDEX = QUANTILE_LEVELS.index(0.5)

FIXED_SEED = 42
FIXED_PREDICTION_LENGTH = 1
FIXED_CONTEXT_LENGTH = 2048
FIXED_BATCH_SIZE = 7
POSITIONS = 7


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _error(status: str, message: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "provider_version": 1,
        "status": status,
        "model_id": MODEL_ID,
        "repo_id": REPO_ID,
        "revision": REVISION,
        "message": message,
    }


def _validate_snapshot(snapshot: Path) -> dict[str, Any]:
    if not snapshot.is_dir():
        raise RuntimeError(f"snapshot directory missing: {snapshot}")

    weight_path = snapshot / WEIGHT_FILENAME
    config_path = snapshot / CONFIG_FILENAME
    if not weight_path.is_file():
        raise RuntimeError(f"weight file missing: {weight_path}")
    if not config_path.is_file():
        raise RuntimeError(f"config file missing: {config_path}")

    weight_sha256 = _sha256(weight_path)
    config_sha256 = _sha256(config_path)
    if EXPECTED_WEIGHT_SHA256 and weight_sha256 != EXPECTED_WEIGHT_SHA256:
        raise RuntimeError(f"weight SHA-256 mismatch: {weight_sha256}")
    if EXPECTED_CONFIG_SHA256 and config_sha256 != EXPECTED_CONFIG_SHA256:
        raise RuntimeError(f"config SHA-256 mismatch: {config_sha256}")

    return {
        "weight_path": str(weight_path),
        "weight_sha256": weight_sha256,
        "config_path": str(config_path),
        "config_sha256": config_sha256,
    }


def default_pipeline_factory(snapshot_path: str, device: str) -> Any:
    """Load the real pipeline. Only runs on the target host, never in unit tests."""
    import torch
    from chronos import Chronos3Pipeline

    torch.manual_seed(FIXED_SEED)
    if device.startswith("cuda"):
        torch.cuda.manual_seed_all(FIXED_SEED)
        torch.cuda.reset_peak_memory_stats(0)
    return Chronos3Pipeline.from_pretrained(
        snapshot_path,
        device_map=device,
        torch_dtype=torch.float32,
        local_files_only=True,
    )


def _to_numpy(item: Any) -> np.ndarray:
    if hasattr(item, "detach"):
        item = item.detach().cpu().numpy()
    return np.asarray(item, dtype=float)


def _peak_vram_bytes(device: str) -> int:
    if device == "cpu":
        return 0
    import torch

    return int(torch.cuda.max_memory_allocated(0))


def run_provider(
    request: dict[str, Any],
    pipeline_factory: Callable[[str, str], Any] | None = None,
) -> dict[str, Any]:
    model_id = str(request.get("model_id") or "")
    repo_id = str(request.get("repo_id") or "")
    revision = str(request.get("revision") or "")
    if model_id != MODEL_ID:
        return _error("PROVIDER_NOT_IMPLEMENTED", f"unsupported model_id: {model_id}")
    if repo_id != REPO_ID:
        return _error("PROVIDER_NOT_IMPLEMENTED", f"unsupported repo_id: {repo_id}")
    if revision != REVISION:
        return _error("PROVIDER_NOT_IMPLEMENTED", f"unsupported revision: {revision}")

    if request.get("local_files_only") is not True:
        return _error("INVALID_REQUEST", "local_files_only must be true")

    if request.get("seed", FIXED_SEED) != FIXED_SEED:
        return _error("INVALID_REQUEST", "seed must be 42")
    if request.get("prediction_length", FIXED_PREDICTION_LENGTH) != FIXED_PREDICTION_LENGTH:
        return _error("INVALID_REQUEST", "prediction_length must be 1")
    if request.get("context_length", FIXED_CONTEXT_LENGTH) != FIXED_CONTEXT_LENGTH:
        return _error("INVALID_REQUEST", "context_length must be 2048")
    if request.get("batch_size", FIXED_BATCH_SIZE) != FIXED_BATCH_SIZE:
        return _error("INVALID_REQUEST", "batch_size must be 7")

    snapshot_value = request.get("snapshot_path")
    if not snapshot_value:
        return _error("MODEL_WEIGHTS_MISSING", "snapshot_path is required")
    snapshot = Path(str(snapshot_value)).resolve()
    try:
        artifact = _validate_snapshot(snapshot)
    except Exception as exc:
        return _error("MODEL_WEIGHTS_MISSING", str(exc))

    history = request.get("history")
    if not isinstance(history, list) or not history:
        return _error("INVALID_REQUEST", "history must be a non-empty list")
    history = history[-FIXED_CONTEXT_LENGTH:]
    try:
        inputs = [
            np.asarray([float(row[f"n{position}"]) for row in history], dtype=np.float32)
            for position in range(1, POSITIONS + 1)
        ]
    except (KeyError, TypeError, ValueError) as exc:
        return _error("INVALID_REQUEST", f"invalid history payload: {exc}")

    device = str(request.get("device") or "cpu")
    factory = pipeline_factory if pipeline_factory is not None else default_pipeline_factory

    try:
        pipeline = factory(str(snapshot_value), device)
        quantiles, means = pipeline.predict_quantiles(
            inputs,
            prediction_length=FIXED_PREDICTION_LENGTH,
            quantile_levels=QUANTILE_LEVELS,
        )
        peak_vram_bytes = _peak_vram_bytes(device)
    except Exception as exc:
        return {
            **_error("PROVIDER_EXECUTION_FAILED", str(exc)),
            "error_type": type(exc).__name__,
            "traceback": traceback.format_exc(),
        }

    try:
        if len(quantiles) != POSITIONS or len(means) != POSITIONS:
            raise ValueError(
                f"expected {POSITIONS} items, got quantiles={len(quantiles)} means={len(means)}"
            )
        quantile_rows = [_to_numpy(item).reshape(len(QUANTILE_LEVELS)) for item in quantiles]
    except Exception as exc:
        return _error("INVALID_OUTPUT", str(exc))

    quantile_matrix = np.stack(quantile_rows)
    if not np.all(np.isfinite(quantile_matrix)):
        return _error("INVALID_OUTPUT", "quantiles contain non-finite values")
    predictions = quantile_matrix[:, MEDIAN_INDEX]

    return {
        "schema_version": 1,
        "provider_version": 1,
        "status": "OK",
        "model_id": MODEL_ID,
        "repo_id": REPO_ID,
        "revision": REVISION,
        "snapshot_path": str(snapshot),
        "device": device,
        "peak_vram_bytes": peak_vram_bytes,
        "predictions": [float(value) for value in predictions],
        "quantiles": quantile_matrix.tolist(),
        "quantile_levels": list(QUANTILE_LEVELS),
        "properties": {
            "library": "chronos",
            "package": "chronos-forecasting",
            "seed": FIXED_SEED,
            "prediction_length": FIXED_PREDICTION_LENGTH,
            "context_length": FIXED_CONTEXT_LENGTH,
            "batch_size": FIXED_BATCH_SIZE,
            "license": "Apache-2.0",
            **artifact,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    parser.add_argument("--response", required=True)
    args = parser.parse_args(argv)

    try:
        request = json.loads(Path(args.request).read_text(encoding="utf-8"))
        response = run_provider(request)
    except Exception as exc:
        response = {
            "schema_version": 1,
            "provider_version": 1,
            "status": "ERROR",
            "message": str(exc),
            "error_type": type(exc).__name__,
        }

    response_path = Path(args.response)
    response_path.parent.mkdir(parents=True, exist_ok=True)
    response_path.write_text(
        json.dumps(response, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
