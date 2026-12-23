"""CPU single-series NeuralForecast routes, without automatic model substitution."""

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

NEURAL_ROUTES = {
    "nf-dlinear": "DLinear",
    "nf-nlinear": "NLinear",
    "nf-nhits": "NHITS",
    "nf-nbeats": "NBEATS",
    "nf-tide": "TiDE",
    "nf-tcn": "TCN",
    "nf-gru": "GRU",
    "nf-lstm": "LSTM",
}


class NeuralSeriesRuntime:
    """Fixed CPU configuration; AutoModels and multivariate models are excluded."""

    def __init__(
        self,
        model_id: str,
        revision: str,
        *,
        input_size: int = 16,
        max_steps: int = 20,
    ):
        if model_id not in NEURAL_ROUTES:
            raise ValueError("unsupported NeuralForecast route")
        if type(input_size) is not int or not 4 <= input_size <= 256:
            raise ValueError("invalid input size")
        if type(max_steps) is not int or not 1 <= max_steps <= 200:
            raise ValueError("invalid training step budget")
        self.spec = get_model_spec(model_id)
        self.revision = revision
        self.input_size = input_size
        self.max_steps = max_steps
        self._runtime: Any = None
        self._length = 0

    def _effective_defaults(self) -> dict[str, Any]:
        params = dict(self.spec.default_params)
        if self.spec.model_id == "nf-nbeats":
            # One-step horizons cannot represent trend or seasonality bases.
            params.update(
                stack_types=["identity"],
                n_blocks=[1],
                mlp_units=[[512, 512]],
            )
        return params

    @property
    def parameter_hash(self) -> str:
        return canonical_sha256(
            {
                "model": self.spec.model_id,
                "defaults": self._effective_defaults(),
                "input_size": self.input_size,
                "max_steps": self.max_steps,
                "h": 1,
                "loss": "MAE",
                "accelerator": "cpu",
                "devices": 1,
                "precision": "32-true",
                "val_size": 0,
            }
        )

    @property
    def environment_hash(self) -> str:
        return canonical_sha256(
            {
                name: version(name)
                for name in ("numpy", "pandas", "torch", "neuralforecast", "pytorch-lightning")
            }
        )

    def describe(self) -> RuntimeCapability:
        return RuntimeCapability(
            self.spec.model_id,
            self.revision,
            tuple(known_games()),
            ("univariate",),
            ("cpu",),
            1,
        )

    def load(self, manifest: RuntimeManifest) -> RuntimeIdentity:
        if os.environ.get("CUDA_VISIBLE_DEVICES") not in ("", "-1"):
            raise ValueError("explicit CPU isolation required")
        if manifest.test_start != manifest.train_end or self._runtime is not None:
            raise ValueError("unsupported gap or already loaded")
        if (
            self.spec.library != "neuralforecast"
            or self.spec.class_name != NEURAL_ROUTES[self.spec.model_id]
            or not self.spec.available
        ):
            raise ValueError("catalog route unavailable")
        from neuralforecast import NeuralForecast
        from neuralforecast.losses.pytorch import MAE

        cls = getattr(import_module("neuralforecast.models"), self.spec.class_name)
        params = self._effective_defaults()
        params.update(
            h=1,
            input_size=self.input_size,
            max_steps=self.max_steps,
            loss=MAE(),
            random_seed=manifest.seed,
            accelerator="cpu",
            devices=1,
            precision="32-true",
            early_stop_patience_steps=-1,
            logger=False,
            enable_checkpointing=False,
            enable_progress_bar=False,
        )
        self._runtime = NeuralForecast(models=[cls(**params)], freq=1)
        return RuntimeIdentity(
            self.revision,
            "cpu",
            self.environment_hash,
            self.parameter_hash,
        )

    def fit(self, history: NDArray[np.float64]) -> None:
        if self._runtime is None or len(history) <= self.input_size:
            raise ValueError("loaded model and sufficient training history required")
        frame = pd.DataFrame(
            {
                "unique_id": "series",
                "ds": np.arange(len(history)),
                "y": history,
            }
        )
        self._runtime.fit(df=frame, val_size=0)
        self._length = len(history)

    def predict(self, horizon: int) -> NDArray[np.float64]:
        if self._runtime is None or not self._length or horizon != 1:
            raise ValueError("fitted one-step model required")
        frame = self._runtime.predict()
        if "unique_id" not in frame.columns:
            frame = frame.reset_index()
        columns = [c for c in frame.columns if c not in {"unique_id", "ds"}]
        if len(columns) != 1 or len(frame) != 1:
            raise ValueError("unexpected NeuralForecast prediction schema")
        if frame["unique_id"].tolist() != ["series"] or frame["ds"].tolist() != [self._length]:
            raise ValueError("unexpected forecast identity")
        return frame[columns[0]].to_numpy(dtype=np.float64)

    def unload(self) -> None:
        self._runtime = None
        self._length = 0
