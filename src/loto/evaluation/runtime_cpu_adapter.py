"""Narrow CPU adapter reusing the existing sklearn RuntimeModel factory."""

from __future__ import annotations

import os
from importlib.metadata import version

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from loto.evaluation.protocol_v2 import canonical_sha256
from loto.evaluation.runtime_lifecycle import RuntimeCapability, RuntimeIdentity
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.game.geometry import known_games
from loto.models.catalog import get_model_spec
from loto.models.factory import RuntimeModel


class RidgeLagRuntime:
    """One-step single-series Ridge. No fallback or implicit HPO."""

    def __init__(self, revision: str, *, lag: int = 3, alpha: float = 1.0):
        if type(lag) is not int or lag < 1:
            raise ValueError("positive integer lag required")
        if isinstance(alpha, bool) or not np.isfinite(alpha) or alpha <= 0:
            raise ValueError("positive finite alpha required")
        self.revision = revision
        self.lag = lag
        self.alpha = float(alpha)
        self._runtime: RuntimeModel | None = None
        self._query: pd.DataFrame | None = None

    @property
    def parameter_hash(self) -> str:
        return canonical_sha256({"lag": self.lag, "alpha": self.alpha})

    @property
    def environment_hash(self) -> str:
        return canonical_sha256(
            {name: version(name) for name in ("numpy", "pandas", "scikit-learn")}
        )

    def describe(self) -> RuntimeCapability:
        return RuntimeCapability(
            "ridge-position",
            self.revision,
            tuple(known_games()),
            ("univariate",),
            ("cpu",),
            1,
        )

    def load(self, manifest: RuntimeManifest) -> RuntimeIdentity:
        if os.environ.get("CUDA_VISIBLE_DEVICES") not in ("", "-1"):
            raise ValueError("explicit CPU isolation required")
        if manifest.test_start != manifest.train_end:
            raise ValueError("gap forecasting is not supported")
        if self._runtime is not None:
            raise RuntimeError("adapter already loaded")
        spec = get_model_spec("ridge-position")
        if not spec.available or spec.library != "sklearn" or spec.class_name != "Ridge":
            raise RuntimeError("expected Ridge factory route unavailable")
        self._runtime = RuntimeModel(spec, {"alpha": self.alpha}, seed=manifest.seed)
        return RuntimeIdentity(
            self.revision,
            "cpu",
            self.environment_hash,
            self.parameter_hash,
        )

    def fit(self, history: NDArray[np.float64]) -> None:
        if self._runtime is None:
            raise RuntimeError("adapter not loaded")
        if len(history) <= self.lag:
            raise ValueError("insufficient history; fallback prohibited")
        windows = np.lib.stride_tricks.sliding_window_view(history, self.lag + 1)
        columns = [f"lag_{i}" for i in range(self.lag)]
        self._runtime.fit_position(pd.DataFrame(windows[:, :-1], columns=columns), windows[:, -1])
        self._query = pd.DataFrame(history[-self.lag :].reshape(1, -1), columns=columns)

    def predict(self, horizon: int) -> NDArray[np.float64]:
        if horizon != 1 or self._runtime is None or self._query is None:
            raise ValueError("one-step fitted Ridge required")
        result = self._runtime.predict_position(self._query).position_values
        if result is None:
            raise ValueError("missing Ridge predictions")
        return np.asarray(result, dtype=np.float64)

    def unload(self) -> None:
        self._runtime = None
        self._query = None
