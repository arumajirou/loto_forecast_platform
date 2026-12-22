from __future__ import annotations

# ruff: noqa: E501
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from loto.models.providers.base import FoundationProvider, FoundationProviderError

ROOT = Path(__file__).resolve().parents[4]
CHRONOS_3_ENV = ROOT / "environments" / "chronos3-py313"
CHRONOS_3_PYTHON = CHRONOS_3_ENV / ".venv" / "bin" / "python"
CHRONOS_3_RUNNER = ROOT / "scripts" / "run_chronos_3_provider.py"
HF_HOME = Path(os.environ.get("HF_HOME", str(Path.home() / ".cache" / "huggingface")))

MODEL_ID = "chronos-3-base"
REPO_ID = "amazon/chronos-3-base"
# Placeholder until T-0606 resolves the reviewed revision SHA.
REVISION = "0000000000000000000000000000000000000000"
QUANTILE_LEVELS = [0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
POSITIONS = [f"n{i}" for i in range(1, 8)]
FIXED_PREDICTION_LENGTH = 1
FIXED_BATCH_SIZE = 7
FIXED_CONTEXT_LENGTH = 2048
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class Chronos3Provider(FoundationProvider):
    """Zero-shot Chronos-3 provider. Runs amazon/chronos-3-base in an isolated env via subprocess.

    Reference: ChronosProvider._run_chronos_2_provider in chronos.py. Not a subclass of it.
    """

    last_quantiles: np.ndarray | None = None
    last_quantile_levels: list[float] | None = None

    def __init__(self, spec: Any, params: dict[str, Any], **kwargs: Any) -> None:
        super().__init__(spec, params, **kwargs)
        self.last_quantiles = None
        self.last_quantile_levels = None
        self._weight_sha256: str | None = None
        self._config_sha256: str | None = None

    def _revision(self) -> str:
        revision = self.params.get("revision", REVISION)
        return "" if revision is None else str(revision)

    def validate_environment(self) -> dict[str, Any]:
        if not CHRONOS_3_PYTHON.is_file():
            raise FoundationProviderError(
                "DEPENDENCY_MISSING", f"Chronos 3 Python missing: {CHRONOS_3_PYTHON}"
            )
        if not CHRONOS_3_RUNNER.is_file():
            raise FoundationProviderError(
                "PROVIDER_NOT_IMPLEMENTED", f"Chronos 3 runner missing: {CHRONOS_3_RUNNER}"
            )
        return {
            "python": str(CHRONOS_3_PYTHON),
            "runner": str(CHRONOS_3_RUNNER),
            "env": str(CHRONOS_3_ENV),
        }

    def load(self) -> Chronos3Provider:
        revision = self._revision()
        if not _SHA_RE.fullmatch(revision):
            raise FoundationProviderError(
                "INVALID_REQUEST",
                f"Chronos 3 revision must be a full 40-character lowercase SHA, got: {revision!r}",
            )
        self.validate_environment()
        return self

    def _snapshot_path(self) -> Path:
        return HF_HOME / "hub" / "models--amazon--chronos-3-base" / "snapshots" / self._revision()

    def predict(self, history: pd.DataFrame) -> np.ndarray:
        columns = POSITIONS + ["draw_date"]
        missing = [column for column in columns if column not in history.columns]
        if missing:
            raise FoundationProviderError("INVALID_REQUEST", f"missing history columns: {missing}")
        if history[POSITIONS].isna().any().any():
            raise FoundationProviderError("INVALID_REQUEST", "history contains NaN in n1..n7")

        self.validate_environment()
        response = self._run_runner(history[columns])
        return self._parse_response(response)

    def _run_runner(self, history: pd.DataFrame) -> dict[str, Any]:
        request = {
            "schema_version": 1,
            "model_id": MODEL_ID,
            "repo_id": REPO_ID,
            "revision": self._revision(),
            "snapshot_path": str(self._snapshot_path()),
            "local_files_only": True,
            "device": self.device,
            "dtype": "float32",
            "seed": self.seed,
            "prediction_length": FIXED_PREDICTION_LENGTH,
            "batch_size": FIXED_BATCH_SIZE,
            "context_length": FIXED_CONTEXT_LENGTH,
            "quantile_levels": list(QUANTILE_LEVELS),
            "history": history.to_dict(orient="records"),
        }

        with tempfile.TemporaryDirectory(prefix="chronos-3-provider-") as tmp:
            request_path = Path(tmp) / "request.json"
            response_path = Path(tmp) / "response.json"
            request_path.write_text(
                json.dumps(request, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            completed = subprocess.run(
                [
                    str(CHRONOS_3_PYTHON),
                    str(CHRONOS_3_RUNNER),
                    "--request",
                    str(request_path),
                    "--response",
                    str(response_path),
                ],
                cwd=ROOT,
                env={**os.environ, "HF_HOME": str(HF_HOME)},
                check=False,
                capture_output=True,
                text=True,
            )
            if not response_path.is_file():
                raise FoundationProviderError(
                    "PROVIDER_EXECUTION_FAILED",
                    f"Chronos 3 runner produced no response; rc={completed.returncode}; "
                    f"stderr={completed.stderr}",
                )
            response = json.loads(response_path.read_text(encoding="utf-8"))

        if response.get("status") != "OK":
            raise FoundationProviderError(
                str(response.get("status", "PROVIDER_EXECUTION_FAILED")),
                str(response.get("message", "Chronos 3 provider failed")),
            )
        return response

    def _parse_response(self, response: dict[str, Any]) -> np.ndarray:
        levels = [float(level) for level in response.get("quantile_levels", [])]
        try:
            quantiles = np.asarray(response["quantiles"], dtype=float)
        except (KeyError, TypeError, ValueError) as exc:
            raise FoundationProviderError("INVALID_OUTPUT", f"unreadable quantiles: {exc}") from exc

        expected_shape = (len(POSITIONS), len(QUANTILE_LEVELS))
        if quantiles.shape != expected_shape:
            raise FoundationProviderError(
                "INVALID_OUTPUT", f"quantiles shape {quantiles.shape} != {expected_shape}"
            )
        if not np.all(np.isfinite(quantiles)):
            raise FoundationProviderError("INVALID_OUTPUT", "quantiles contain non-finite values")
        if np.any(np.diff(quantiles, axis=1) < 0):
            raise FoundationProviderError(
                "INVALID_OUTPUT", "quantiles decrease along the level axis"
            )
        if levels != QUANTILE_LEVELS:
            raise FoundationProviderError("INVALID_OUTPUT", f"unexpected quantile_levels: {levels}")

        properties = response.get("properties", {})
        self._weight_sha256 = properties.get("weight_sha256")
        self._config_sha256 = properties.get("config_sha256")
        self.last_quantiles = quantiles
        self.last_quantile_levels = list(QUANTILE_LEVELS)

        median_index = QUANTILE_LEVELS.index(0.5)
        predictions = quantiles[:, median_index].astype(float)
        if not np.all(np.isfinite(predictions)):
            raise FoundationProviderError("INVALID_OUTPUT", "predictions contain non-finite values")
        return predictions

    def inspect_properties(self) -> dict[str, Any]:
        properties = super().inspect_properties()
        properties.update(
            {
                "repo_id": REPO_ID,
                "revision": self._revision(),
                "quantile_levels": list(QUANTILE_LEVELS),
                "weight_sha256": self._weight_sha256,
                "config_sha256": self._config_sha256,
            }
        )
        return properties
