"""Single-series StatsForecast route using the existing catalog identities."""

from __future__ import annotations

import os
from importlib import import_module
from importlib.metadata import version
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from loto.evaluation.protocol_v2 import canonical_sha256
from loto.evaluation.runtime_lifecycle import RuntimeCapability, RuntimeIdentity
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.game.geometry import known_games
from loto.models.catalog import get_model_spec

SUPPORTED = {
    "stats-naive": "Naive",
    "stats-historic-average": "HistoricAverage",
    "stats-autoarima": "AutoARIMA",
    "stats-autoets": "AutoETS",
    "stats-autotheta": "AutoTheta",
    "stats-autoces": "AutoCES",
}


class StatsSeriesRuntime:
    """CPU-only explicit catalog route. No fallback model or outer HPO."""

    def __init__(self, model_id: str, revision: str, *, params: dict[str, Any] | None = None):
        if model_id not in SUPPORTED:
            raise ValueError("unsupported statistical model")
        self.spec = get_model_spec(model_id)
        if self.spec.library != "statsforecast" or self.spec.class_name != SUPPORTED[model_id]:
            raise ValueError("catalog route mismatch")
        self.revision = revision
        self.params = self.spec.default_params | (params or {})
        self._runtime: Any = None
        self._length = 0
        self._horizon = 0

    @property
    def parameter_hash(self) -> str:
        return canonical_sha256({"model": self.spec.model_id, "params": self.params})

    @property
    def environment_hash(self) -> str:
        return canonical_sha256(
            {name: version(name) for name in ("numpy", "pandas", "statsforecast")}
        )

    def describe(self) -> RuntimeCapability:
        return RuntimeCapability(
            self.spec.model_id,
            self.revision,
            tuple(known_games()),
            ("univariate",),
            ("cpu",),
            60,
        )

    def load(self, manifest: RuntimeManifest) -> RuntimeIdentity:
        if os.environ.get("CUDA_VISIBLE_DEVICES") not in ("", "-1"):
            raise ValueError("explicit CPU isolation required")
        if manifest.test_start != manifest.train_end:
            raise ValueError("gap forecasting is not supported")
        if self._runtime is not None:
            raise RuntimeError("adapter already loaded")
        if not self.spec.available:
            raise ModuleNotFoundError("StatsForecast unavailable")
        from statsforecast import StatsForecast

        cls = getattr(import_module("statsforecast.models"), self.spec.class_name)
        model = cls(**self.params)
        self._runtime = StatsForecast(models=[model], freq=1, n_jobs=1)
        self._horizon = manifest.horizon
        return RuntimeIdentity(
            self.revision,
            "cpu",
            self.environment_hash,
            self.parameter_hash,
        )

    def fit(self, history: NDArray[np.float64]) -> None:
        if self._runtime is None or len(history) < 2:
            raise ValueError("loaded model and sufficient history required")
        frame = pd.DataFrame(
            {
                "unique_id": "series",
                "ds": np.arange(len(history), dtype=np.int64),
                "y": history,
            }
        )
        self._runtime.fit(df=frame)
        self._length = len(history)

    def predict(self, horizon: int) -> NDArray[np.float64]:
        if self._runtime is None or not self._length or horizon != self._horizon:
            raise ValueError("fitted model and fixed horizon required")
        frame = self._runtime.predict(h=horizon)
        if "unique_id" not in frame.columns:
            frame = frame.reset_index()
        columns = [c for c in frame.columns if c not in {"unique_id", "ds"}]
        if len(columns) != 1 or len(frame) != horizon:
            raise ValueError("unexpected forecast schema")
        if not frame["unique_id"].eq("series").all():
            raise ValueError("unexpected forecast series")
        if frame["ds"].tolist() != list(range(self._length, self._length + horizon)):
            raise ValueError("unexpected forecast target indexes")
        return frame[columns[0]].to_numpy(dtype=np.float64)

    def unload(self) -> None:
        self._runtime = None
        self._length = 0
        self._horizon = 0
