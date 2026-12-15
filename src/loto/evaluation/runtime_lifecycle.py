"""Single-series runtime contract with explicit capability and cleanup checks.

Adapters are trusted in-process components, not a security sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from loto.evaluation.runtime_manifest import RuntimeManifest


@dataclass(frozen=True)
class RuntimeCapability:
    model_id: str
    revision: str
    games: tuple[str, ...]
    modes: tuple[str, ...]
    devices: tuple[str, ...]
    max_horizon: int


@dataclass(frozen=True)
class RuntimeIdentity:
    revision: str
    device: str
    environment_hash: str
    parameter_hash: str


class SeriesRuntime(Protocol):
    def describe(self) -> RuntimeCapability: ...
    def load(self, manifest: RuntimeManifest) -> RuntimeIdentity: ...
    def fit(self, history: NDArray[np.float64]) -> None: ...
    def predict(self, horizon: int) -> NDArray[np.float64]: ...
    def unload(self) -> None: ...


@dataclass(frozen=True)
class RuntimePrediction:
    values: tuple[float, ...]
    stages: tuple[str, ...]


def execute_series(
    manifest: RuntimeManifest,
    adapter: SeriesRuntime,
    history: NDArray[np.float64],
) -> RuntimePrediction:
    """Run an explicitly supported univariate route, with no silent fallback.

    History is an already selected training slice. Dataset/split verification,
    OS resource enforcement and prediction sealing belong to the outer runner.
    Exogenous input is deliberately blocked until its causal contract is wired.
    """
    capability = adapter.describe()
    if (
        capability.model_id != manifest.model_id
        or capability.revision != manifest.model_revision
        or manifest.game not in capability.games
        or manifest.mode not in capability.modes
        or manifest.device not in capability.devices
        or manifest.horizon > capability.max_horizon
        or manifest.mode != "univariate"
    ):
        raise ValueError("unsupported runtime capability")
    raw = np.asarray(history)
    if raw.dtype.kind not in "fiu" or raw.shape != (manifest.train_end - manifest.train_start,):
        raise ValueError("invalid training series shape or type")
    train = raw.astype(np.float64, copy=True)
    if not np.isfinite(train).all():
        raise ValueError("nonfinite training history")
    stages = ["DESCRIBED"]
    try:
        identity = adapter.load(manifest)
        if identity != RuntimeIdentity(
            manifest.model_revision,
            manifest.device,
            manifest.environment_hash,
            manifest.parameter_hash,
        ):
            raise ValueError("runtime identity mismatch")
        stages.append("LOADED")
        adapter.fit(train)
        stages.append("FITTED")
        output = np.asarray(adapter.predict(manifest.horizon))
        stages.append("PREDICTED")
        if output.dtype.kind not in "fiu" or output.shape != (manifest.horizon,):
            raise ValueError("invalid prediction shape or type")
        prediction = output.astype(np.float64)
        if not np.isfinite(prediction).all():
            raise ValueError("nonfinite prediction")
        values = tuple(float(value) for value in prediction)
        stages.append("VALIDATED")
    finally:
        adapter.unload()
    stages.append("UNLOADED")
    return RuntimePrediction(values, tuple(stages))
