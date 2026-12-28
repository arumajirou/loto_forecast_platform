#!/usr/bin/env python3
"""Fixed-parameter runner for amazon/chronos-3-base (T-0603, REQ-009..REQ-011).

Contract: specs/006-chronos3-provider/design.md "Runner interface".
torch and chronos are imported only inside functions, so this module loads
and is tested without them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from loto.game.geometry import geometry_for

MODEL_ID = "chronos-3-base"
REPO_ID = "amazon/chronos-3-base"
# Resolved in T-0606 (Hub main at that time).
REVISION = "b65dbfd2bd25406babf520e5da5a13a5e94beca2"

WEIGHT_FILENAME = "model.safetensors"
CONFIG_FILENAME = "config.json"

# "" = not checked here. Hashes recorded in tasks.yaml T-0606; the runner tests use a fake snapshot.
EXPECTED_WEIGHT_SHA256 = "ff8ec0605f8fa6114fa8b9a379a016babb547c7dada91c007ac9bea7643a8ccc"
EXPECTED_CONFIG_SHA256 = "1ddbfda3e4cdd21e7c00868d15e23a2d4ae7ec2c6afef832cd487518b246322b"

QUANTILE_LEVELS = [0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
MEDIAN_INDEX = QUANTILE_LEVELS.index(0.5)

SERIES_COUNT = 7
POSITIONS = [f"n{position}" for position in range(1, SERIES_COUNT + 1)]
SUPPORTED_DEVICES = ("cpu", "cuda")

FIXED_SEED = 42
FIXED_PREDICTION_LENGTH = 1
FIXED_CONTEXT_LENGTH = 2048
FIXED_BATCH_SIZE = 7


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
        raise RuntimeError(f"fixed snapshot missing: {snapshot}")

    weight_path = snapshot / WEIGHT_FILENAME
    config_path = snapshot / CONFIG_FILENAME

    if not weight_path.is_file():
        raise RuntimeError(f"fixed weight missing: {weight_path}")
    if not config_path.is_file():
        raise RuntimeError(f"fixed config missing: {config_path}")

    weight_sha256 = _sha256(weight_path)
    config_sha256 = _sha256(config_path)

    if EXPECTED_WEIGHT_SHA256 and weight_sha256 != EXPECTED_WEIGHT_SHA256:
        raise RuntimeError(f"weight SHA-256 mismatch: {weight_sha256}")
    if EXPECTED_CONFIG_SHA256 and config_sha256 != EXPECTED_CONFIG_SHA256:
        raise RuntimeError(f"config SHA-256 mismatch: {config_sha256}")

    return {
        "snapshot_path": str(snapshot),
        "weight_path": str(weight_path),
        "weight_sha256": weight_sha256,
        "config_path": str(config_path),
        "config_sha256": config_sha256,
    }


def _flatten(value: Any) -> list[float]:
    """Flatten a numpy array, torch tensor, or nested list into floats."""
    if hasattr(value, "detach"):
        value = value.detach().cpu()
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, (list, tuple)):
        flat: list[float] = []
        for item in value:
            flat.extend(_flatten(item))
        return flat
    return [float(value)]


def _cuda_available() -> bool:
    import torch

    return bool(torch.cuda.is_available())


def _peak_vram_bytes(device: str) -> int:
    if device != "cuda":
        return 0
    import torch

    return int(torch.cuda.max_memory_allocated(0))


class _TensorInputPipeline:
    """Converts list inputs to float32 tensors, as the Chronos pipeline expects."""

    def __init__(self, pipeline: Any, torch_module: Any) -> None:
        self._pipeline = pipeline
        self._torch = torch_module

    def predict_quantiles(
        self,
        inputs: list[list[float]],
        prediction_length: int | None = None,
        quantile_levels: list[float] | None = None,
        **kwargs: Any,
    ) -> Any:
        tensors = [self._torch.tensor(series, dtype=self._torch.float32) for series in inputs]
        return self._pipeline.predict_quantiles(
            tensors,
            prediction_length=prediction_length,
            quantile_levels=quantile_levels,
            **kwargs,
        )


def default_pipeline_factory(snapshot_path: str, device: str) -> Any:
    import torch
    from chronos import BaseChronosPipeline

    torch.manual_seed(FIXED_SEED)
    if device == "cuda":
        torch.cuda.manual_seed_all(FIXED_SEED)
        torch.cuda.set_device(0)
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats(0)

    pipeline = BaseChronosPipeline.from_pretrained(
        snapshot_path,
        device_map=device,
        torch_dtype=torch.float32,
        local_files_only=True,
    )

    model = getattr(pipeline, "model", None)
    if model is None:
        model = getattr(pipeline, "inner_model", None)
    if model is None:
        raise RuntimeError("loaded pipeline exposes no model")

    if device == "cuda":
        parameter_device = next(model.parameters()).device.type
        if parameter_device != "cuda":
            raise RuntimeError(f"model did not load on CUDA: {parameter_device}")

    return _TensorInputPipeline(pipeline, torch)


def run_provider(
    request: dict[str, Any],
    pipeline_factory: Callable[[str, str], Any] | None = None,
) -> dict[str, Any]:
    model_id = request.get("model_id", MODEL_ID)
    repo_id = request.get("repo_id", REPO_ID)
    revision = request.get("revision", REVISION)

    if model_id != MODEL_ID:
        return _error("PROVIDER_NOT_IMPLEMENTED", f"unsupported model_id: {model_id}")
    if repo_id != REPO_ID:
        return _error("PROVIDER_NOT_IMPLEMENTED", f"unsupported repo_id: {repo_id}")
    if revision != REVISION:
        return _error("PROVIDER_NOT_IMPLEMENTED", f"unsupported revision: {revision}")

    if request.get("local_files_only", True) is not True:
        return _error("INVALID_REQUEST", "local_files_only must be true")

    device = request.get("device", "cpu")
    if device not in SUPPORTED_DEVICES:
        return _error("INVALID_REQUEST", f"device must be one of {SUPPORTED_DEVICES}")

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
    if not isinstance(history, list):
        return _error("INVALID_REQUEST", "history must be a list")
    if len(history) < 2:
        return _error("INVALID_REQUEST", "history must contain at least 2 rows")

    history = history[-FIXED_CONTEXT_LENGTH:]
    game = request.get("game", "loto7")
    try:
        geometry = geometry_for(game)
    except ValueError as exc:
        return _error("INVALID_REQUEST", str(exc))
    columns = geometry.column_names()
    count = len(columns)
    prefix = "d" if geometry.family == "digits" else "n"
    pattern = re.compile(rf"^{prefix}\d+$")
    column_set = set(columns)
    try:
        for row in history:
            if {key for key in row if pattern.match(key)} != column_set:
                return _error(
                    "INVALID_REQUEST",
                    f"history position columns do not match game={game!r}",
                )
        inputs = [[float(row[column]) for row in history] for column in columns]
    except Exception as exc:
        return _error("INVALID_REQUEST", f"invalid history payload: {exc}")
    if not all(math.isfinite(value) for series in inputs for value in series):
        return _error("INVALID_REQUEST", "history contains non-finite values")

    factory = pipeline_factory if pipeline_factory is not None else default_pipeline_factory

    try:
        if device == "cuda" and not _cuda_available():
            return _error("CUDA_UNAVAILABLE", "CUDA is unavailable")

        pipeline = factory(str(snapshot), device)
        quantiles, means = pipeline.predict_quantiles(
            inputs=inputs,
            prediction_length=FIXED_PREDICTION_LENGTH,
            quantile_levels=QUANTILE_LEVELS,
            batch_size=FIXED_BATCH_SIZE,
            context_length=FIXED_CONTEXT_LENGTH,
            cross_learning=False,
            snap_integers=False,
            symmetric_averaging=True,
            trend_differencing=False,
            context_upsampling=True,
            clip_nonnegative=True,
        )

        if len(quantiles) != count:
            raise RuntimeError(f"unexpected quantile list length: {len(quantiles)}")
        if len(means) != count:
            raise RuntimeError(f"unexpected mean list length: {len(means)}")

        quantile_rows: list[list[float]] = []
        for index, item in enumerate(quantiles):
            row = _flatten(item)
            if len(row) != len(QUANTILE_LEVELS):
                raise RuntimeError(f"unexpected quantile size at index {index}: {len(row)}")
            if not all(math.isfinite(value) for value in row):
                raise RuntimeError(f"quantiles contain non-finite values at index {index}")
            if any(later < earlier for earlier, later in zip(row, row[1:], strict=False)):
                raise RuntimeError(f"quantiles are not non-decreasing at index {index}")
            quantile_rows.append(row)

        for index, item in enumerate(means):
            if len(_flatten(item)) != 1:
                raise RuntimeError(f"unexpected mean size at index {index}")

        predictions = [row[MEDIAN_INDEX] for row in quantile_rows]
        peak_vram_bytes = _peak_vram_bytes(device)
        if device == "cuda" and peak_vram_bytes <= 0:
            raise RuntimeError(f"non-positive peak VRAM: {peak_vram_bytes}")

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
            "predictions": predictions,
            "prediction_shape": [count],
            "quantiles": quantile_rows,
            "quantile_levels": list(QUANTILE_LEVELS),
            "finite": True,
            "properties": {
                "library": "chronos",
                "package": "chronos-forecasting",
                "backend": "torch",
                "context_length": FIXED_CONTEXT_LENGTH,
                "maximum_context_length": FIXED_CONTEXT_LENGTH,
                "prediction_length": FIXED_PREDICTION_LENGTH,
                "batch_size": FIXED_BATCH_SIZE,
                "cross_learning": False,
                "snap_integers": False,
                "symmetric_averaging": True,
                "trend_differencing": False,
                "context_upsampling": True,
                "clip_nonnegative": True,
                "seed": FIXED_SEED,
                **artifact,
            },
        }
    except Exception as exc:
        response = _error("ERROR", f"{type(exc).__name__}: {exc}")
        response["error_type"] = type(exc).__name__
        response["traceback"] = traceback.format_exc()
        return response


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    parser.add_argument("--response", required=True)
    args = parser.parse_args(argv)

    request_path = Path(args.request)
    response_path = Path(args.response)

    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        if not isinstance(request, dict):
            raise ValueError("request must be a JSON object")
        response = run_provider(request)
    except Exception as exc:
        response = _error("INVALID_REQUEST", f"{type(exc).__name__}: {exc}")

    response_path.parent.mkdir(parents=True, exist_ok=True)
    response_path.write_text(
        json.dumps(response, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
