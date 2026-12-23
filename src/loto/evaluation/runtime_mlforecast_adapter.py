"""Explicit single-series MLForecast CPU routes."""

from __future__ import annotations

import os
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


class MLForecastSeriesRuntime:
    def __init__(self, model_id: str, revision: str, *, lags: tuple[int, ...] = (1, 2, 3)):
        if model_id not in {"mlforecast-ridge", "mlforecast-lightgbm"}:
            raise ValueError("unsupported MLForecast route")
        if not lags or any(type(lag) is not int or lag < 1 for lag in lags):
            raise ValueError("positive integer lags required")
        if tuple(sorted(set(lags))) != lags:
            raise ValueError("unique sorted lags required")
        self.spec = get_model_spec(model_id)
        self.revision = revision
        self.lags = lags
        self._runtime: Any = None
        self._length = 0
        self._horizon = 0

    @property
    def parameter_hash(self) -> str:
        return canonical_sha256(
            {
                "model": self.spec.model_id,
                "lags": self.lags,
                "params": self._params(),
            }
        )

    def _params(self) -> dict[str, Any]:
        params = dict(self.spec.default_params)
        if self.spec.model_id == "mlforecast-lightgbm":
            params.update(device_type="cpu", n_jobs=1, verbosity=-1)
        return params

    @property
    def environment_hash(self) -> str:
        packages = ["numpy", "pandas", "mlforecast", "scikit-learn"]
        if self.spec.model_id == "mlforecast-lightgbm":
            packages.append("lightgbm")
        return canonical_sha256({name: version(name) for name in packages})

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
        if manifest.test_start != manifest.train_end or self._runtime is not None:
            raise ValueError("unsupported gap or already loaded")
        if self.spec.library != "mlforecast" or not self.spec.available:
            raise ValueError("catalog route unavailable")
        from mlforecast import MLForecast

        params = self._params()
        if self.spec.model_id == "mlforecast-ridge" and self.spec.class_name == "Ridge":
            from sklearn.linear_model import Ridge

            estimator = Ridge(**params)
        elif (
            self.spec.model_id == "mlforecast-lightgbm" and self.spec.class_name == "LGBMRegressor"
        ):
            from lightgbm import LGBMRegressor

            estimator = LGBMRegressor(random_state=manifest.seed, **params)
        else:
            raise ValueError("catalog class mismatch")
        self._runtime = MLForecast(
            models={self.spec.model_id: estimator},
            freq=1,
            lags=list(self.lags),
            num_threads=1,
        )
        self._horizon = manifest.horizon
        return RuntimeIdentity(
            self.revision,
            "cpu",
            self.environment_hash,
            self.parameter_hash,
        )

    def fit(self, history: NDArray[np.float64]) -> None:
        if self._runtime is None or len(history) <= max(self.lags):
            raise ValueError("loaded model and sufficient history required")
        frame = pd.DataFrame(
            {
                "unique_id": "series",
                "ds": np.arange(len(history)),
                "y": history,
            }
        )
        self._runtime.fit(frame)
        self._length = len(history)

    def predict(self, horizon: int) -> NDArray[np.float64]:
        if self._runtime is None or not self._length or horizon != self._horizon:
            raise ValueError("fixed fitted horizon required")
        frame = self._runtime.predict(horizon)
        if set(frame.columns) != {"unique_id", "ds", self.spec.model_id}:
            raise ValueError("unexpected forecast schema")
        if len(frame) != horizon or not frame["unique_id"].eq("series").all():
            raise ValueError("unexpected forecast series")
        if frame["ds"].tolist() != list(range(self._length, self._length + horizon)):
            raise ValueError("unexpected forecast indexes")
        return frame[self.spec.model_id].to_numpy(dtype=np.float64)

    def unload(self) -> None:
        self._runtime = None
        self._length = 0
        self._horizon = 0
