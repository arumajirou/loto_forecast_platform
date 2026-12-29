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

from loto.game.geometry import geometry_for
from loto.models.catalog import ModelSpec
from loto.models.providers.base import FoundationProvider, FoundationProviderError

ROOT = Path(__file__).resolve().parents[4]
CHRONOS_3_ENV = ROOT / "environments" / "chronos3-py313"
CHRONOS_3_PYTHON = CHRONOS_3_ENV / ".venv" / "bin" / "python"
CHRONOS_3_RUNNER = ROOT / "scripts" / "run_chronos_3_provider.py"

MODEL_ID = "chronos-3-base"
REPO_ID = "amazon/chronos-3-base"
# amazon/chronos-3-base main, resolved in T-0606.
REVISION = "b65dbfd2bd25406babf520e5da5a13a5e94beca2"
QUANTILE_LEVELS = [0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
MEDIAN_INDEX = QUANTILE_LEVELS.index(0.5)
SERIES_COUNT = 7
POSITIONS = [f"n{position}" for position in range(1, SERIES_COUNT + 1)]
FIXED_SEED = 42
FIXED_PREDICTION_LENGTH = 1
FIXED_BATCH_SIZE = 7
FIXED_CONTEXT_LENGTH = 2048

_SHA_PATTERN = re.compile(r"[0-9a-f]{40}")


def _hf_home() -> Path:
    return Path(os.environ.get("HF_HOME", str(Path.home() / ".cache" / "huggingface")))


def _fixed_snapshot_path(revision: str) -> Path:
    repo_cache = "models--" + REPO_ID.replace("/", "--")
    return _hf_home() / "hub" / repo_cache / "snapshots" / revision


class Chronos3Provider(FoundationProvider):
    def __init__(
        self, spec: ModelSpec, params: dict[str, Any], *, seed: int, device: str, precision: str
    ):
        super().__init__(spec, params, seed=seed, device=device, precision=precision)
        self._game: str = str(self.params.get("game", "loto7"))
        self._columns: list[str] = list(geometry_for(self._game).column_names())
        self._positions: int = len(self._columns)
        self.last_quantiles: np.ndarray | None = None
        self.last_quantile_levels: list[float] | None = None
        self.resolved: dict[str, Any] | None = None

    def validate_environment(self) -> dict[str, Any]:
        if not CHRONOS_3_PYTHON.is_file():
            raise FoundationProviderError(
                "DEPENDENCY_MISSING",
                f"Chronos 3 Python missing: {CHRONOS_3_PYTHON}",
            )
        if not CHRONOS_3_RUNNER.is_file():
            raise FoundationProviderError(
                "PROVIDER_NOT_IMPLEMENTED",
                f"Chronos 3 runner missing: {CHRONOS_3_RUNNER}",
            )
        return {
            "environment": str(CHRONOS_3_ENV),
            "python": str(CHRONOS_3_PYTHON),
            "runner": str(CHRONOS_3_RUNNER),
        }

    def _checked_revision(self) -> str:
        revision = self.params.get("revision", REVISION)
        if not isinstance(revision, str) or _SHA_PATTERN.fullmatch(revision) is None:
            raise FoundationProviderError(
                "INVALID_REQUEST",
                f"Chronos 3 revision must be a 40-character lowercase commit SHA: {revision!r}",
            )
        return revision

    def load(self) -> Chronos3Provider:
        self._checked_revision()
        self.validate_environment()
        return self

    def predict(self, history: pd.DataFrame) -> np.ndarray:
        columns = [*self._columns, "draw_date"]
        missing = [column for column in columns if column not in history.columns]
        if missing:
            raise FoundationProviderError(
                "INVALID_REQUEST",
                f"missing history columns: {missing}",
            )

        frame = history[columns]
        try:
            values = frame[self._columns].to_numpy(dtype=float)
        except (TypeError, ValueError) as exc:
            raise FoundationProviderError(
                "INVALID_REQUEST",
                f"history values must be numeric: {exc}",
            ) from exc
        if not np.isfinite(values).all():
            raise FoundationProviderError(
                "INVALID_REQUEST",
                "history contains NaN or non-finite values",
            )

        revision = self._checked_revision()
        self.validate_environment()

        request = {
            "schema_version": 1,
            "game": self._game,
            "model_id": MODEL_ID,
            "repo_id": REPO_ID,
            "revision": revision,
            "snapshot_path": str(_fixed_snapshot_path(revision)),
            "local_files_only": True,
            "device": self.device,
            "dtype": "float32",
            "seed": FIXED_SEED,
            "prediction_length": FIXED_PREDICTION_LENGTH,
            "batch_size": FIXED_BATCH_SIZE,
            "context_length": FIXED_CONTEXT_LENGTH,
            "quantile_levels": list(QUANTILE_LEVELS),
            "history": frame.to_dict(orient="records"),
        }

        response = self._run_runner(request)

        quantiles = self._validated_quantiles(response)
        predictions = self._validated_predictions(response, quantiles)

        self.last_quantiles = quantiles
        self.last_quantile_levels = list(QUANTILE_LEVELS)
        properties = response.get("properties") or {}
        self.resolved = {
            "repo_id": response.get("repo_id"),
            "revision": response.get("revision"),
            "snapshot_path": response.get("snapshot_path"),
            "weight_path": properties.get("weight_path"),
            "weight_sha256": properties.get("weight_sha256"),
            "config_sha256": properties.get("config_sha256"),
        }
        return predictions

    def _run_runner(self, request: dict[str, Any]) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="chronos-3-provider-") as tmp:
            tmp_path = Path(tmp)
            request_path = tmp_path / "request.json"
            response_path = tmp_path / "response.json"
            request_path.write_text(
                json.dumps(request, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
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
                env={**os.environ, "HF_HOME": str(_hf_home())},
                check=False,
                capture_output=True,
                text=True,
            )

            if not response_path.is_file():
                raise FoundationProviderError(
                    "PROVIDER_EXECUTION_FAILED",
                    (
                        "Chronos 3 runner produced no response; "
                        f"rc={completed.returncode}; stderr={completed.stderr}"
                    ),
                )

            try:
                response = json.loads(response_path.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise FoundationProviderError(
                    "PROVIDER_EXECUTION_FAILED",
                    f"Chronos 3 runner wrote invalid JSON: {exc}",
                ) from exc

        if not isinstance(response, dict):
            raise FoundationProviderError(
                "PROVIDER_EXECUTION_FAILED",
                "Chronos 3 runner response is not a JSON object",
            )
        if response.get("status") != "OK":
            raise FoundationProviderError(
                str(response.get("status", "PROVIDER_EXECUTION_FAILED")),
                str(response.get("message", "Chronos 3 provider failed")),
            )
        return response

    def _validated_quantiles(self, response: dict[str, Any]) -> np.ndarray:
        try:
            quantiles = np.asarray(response["quantiles"], dtype=float)
        except (KeyError, TypeError, ValueError) as exc:
            raise FoundationProviderError(
                "INVALID_OUTPUT",
                f"Chronos 3 quantiles unreadable: {exc}",
            ) from exc

        if quantiles.shape != (self._positions, len(QUANTILE_LEVELS)):
            raise FoundationProviderError(
                "INVALID_OUTPUT",
                f"unexpected Chronos 3 quantile shape: {quantiles.shape}",
            )
        if not np.isfinite(quantiles).all():
            raise FoundationProviderError("INVALID_OUTPUT", "Chronos 3 quantiles are not finite")
        if np.any(np.diff(quantiles, axis=1) < 0):
            raise FoundationProviderError(
                "INVALID_OUTPUT",
                "Chronos 3 quantiles decrease along the level axis",
            )
        if response.get("quantile_levels") != QUANTILE_LEVELS:
            raise FoundationProviderError(
                "INVALID_OUTPUT",
                "Chronos 3 quantile_levels differ from the fixed levels",
            )
        return quantiles

    def _validated_predictions(self, response: dict[str, Any], quantiles: np.ndarray) -> np.ndarray:
        try:
            values = np.asarray(response["predictions"], dtype=float)
        except (KeyError, TypeError, ValueError) as exc:
            raise FoundationProviderError(
                "INVALID_OUTPUT",
                f"Chronos 3 predictions unreadable: {exc}",
            ) from exc

        if values.shape != (self._positions,):
            raise FoundationProviderError(
                "INVALID_OUTPUT",
                f"unexpected Chronos 3 prediction shape: {values.shape}",
            )
        if not np.isfinite(values).all():
            raise FoundationProviderError("INVALID_OUTPUT", "Chronos 3 predictions are not finite")
        if not np.allclose(values, quantiles[:, MEDIAN_INDEX]):
            raise FoundationProviderError(
                "INVALID_OUTPUT",
                "Chronos 3 predictions must equal the 0.5 quantile",
            )
        return values

    def inspect_properties(self) -> dict[str, Any]:
        properties = super().inspect_properties()
        properties.update(
            {
                "repo_id": REPO_ID,
                "revision": str(self.params.get("revision", REVISION)),
                "quantile_levels": list(QUANTILE_LEVELS),
            }
        )
        if self.resolved is not None:
            properties["weight_sha256"] = self.resolved.get("weight_sha256")
            properties["config_sha256"] = self.resolved.get("config_sha256")
        return properties
