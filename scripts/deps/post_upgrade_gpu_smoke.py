#!/usr/bin/env python3
"""Post-upgrade runtime smoke for the root environment.

Targets torch 2.15 / transformers 5 / neuralforecast 3.4.

Checks, in order, and writes one JSON result:
1. package versions match the lock (torch, transformers, huggingface-hub, neuralforecast,
   pytorch-lightning);
2. device availability (CUDA capability on GPU runs);
3. a float32 matmul on the device with a finite result;
4. a tiny neuralforecast MLP fit + predict on synthetic data (5 steps) with finite output;
5. peak VRAM (0 on CPU) and release of cached memory.

This is a smoke check, not a model runtime certification. Usage:
    uv run python scripts/deps/post_upgrade_gpu_smoke.py --device cuda --output /tmp/smoke.json
Exit code 0 = PASS, 1 = FAIL (the JSON says which check failed).
"""

from __future__ import annotations

import argparse
import importlib.metadata as metadata
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

EXPECTED = {
    "torch": "2.15.0",
    "transformers": "5.27.1",
    "huggingface-hub": "2.8.0",
    "neuralforecast": "3.4.1",
    "pytorch-lightning": "2.6.6",
}


def check_versions() -> dict[str, Any]:
    found = {name: metadata.version(name) for name in EXPECTED}
    mismatched = {
        name: {"expected": EXPECTED[name], "found": version}
        for name, version in found.items()
        if not version.startswith(EXPECTED[name])
    }
    return {"ok": not mismatched, "found": found, "mismatched": mismatched}


def check_device(device: str) -> dict[str, Any]:
    import torch

    if device == "cpu":
        return {"ok": True, "device": "cpu"}
    if not torch.cuda.is_available():
        return {"ok": False, "device": device, "error": "CUDA unavailable"}
    return {
        "ok": True,
        "device": device,
        "name": torch.cuda.get_device_name(0),
        "capability": list(torch.cuda.get_device_capability(0)),
        "torch_cuda": torch.version.cuda,
    }


def check_matmul(device: str) -> dict[str, Any]:
    import torch

    torch.manual_seed(42)
    a = torch.randn(512, 512, device=device)
    b = torch.randn(512, 512, device=device)
    value = float((a @ b).sum().item())
    return {"ok": math.isfinite(value), "sum": value}


def check_neuralforecast(device: str) -> dict[str, Any]:
    import numpy as np
    import pandas as pd
    from neuralforecast import NeuralForecast
    from neuralforecast.models import MLP

    rng = np.random.default_rng(7)
    frame = pd.DataFrame(
        {
            "unique_id": "n1",
            "ds": pd.date_range("2020-01-06", periods=200, freq="W-MON"),
            "y": rng.integers(1, 32, size=200).astype(float),
        }
    )
    accelerator = "gpu" if device.startswith("cuda") else "cpu"
    model = MLP(
        h=1,
        input_size=24,
        max_steps=5,
        random_seed=42,
        accelerator=accelerator,
        devices=1,
        enable_progress_bar=False,
        enable_model_summary=False,
        logger=False,
    )
    forecast = NeuralForecast(models=[model], freq="W-MON")
    forecast.fit(frame)
    prediction = forecast.predict()
    values = prediction["MLP"].to_numpy(dtype=float)
    return {
        "ok": bool(values.shape == (1,) and np.isfinite(values).all()),
        "shape": list(values.shape),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="cuda", choices=["cuda", "cpu"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    result: dict[str, Any] = {"schema_version": 1, "device": args.device, "checks": {}}
    started = time.time()
    status = "PASS"
    for name, check in (
        ("versions", check_versions),
        ("device", lambda: check_device(args.device)),
        ("matmul", lambda: check_matmul(args.device)),
        ("neuralforecast", lambda: check_neuralforecast(args.device)),
    ):
        try:
            outcome = check()
        except Exception as exc:  # recorded, never hidden
            outcome = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        result["checks"][name] = outcome
        if not outcome.get("ok"):
            status = "FAIL"
            break

    import torch

    if args.device == "cuda" and torch.cuda.is_available():
        result["peak_vram_bytes"] = int(torch.cuda.max_memory_allocated(0))
        torch.cuda.empty_cache()
        result["vram_after_release_bytes"] = int(torch.cuda.memory_allocated(0))
    else:
        result["peak_vram_bytes"] = 0
    result["status"] = status
    result["seconds"] = round(time.time() - started, 2)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": status, "output": str(args.output)}))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
