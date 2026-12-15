"""Bounded NeuralForecast AutoModel CPU route using the existing planner."""

from __future__ import annotations

import os
from dataclasses import replace
from importlib.metadata import version
from typing import Any, Literal

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from loto.evaluation.protocol_v2 import canonical_sha256
from loto.evaluation.runtime_lifecycle import RuntimeCapability, RuntimeIdentity
from loto.evaluation.runtime_manifest import RuntimeManifest
from loto.game.geometry import known_games
from loto.models.catalog import get_model_spec
from loto.models.neuralforecast_adapter import (
    AutoModelRequest,
    construct_auto_model,
    resolve_auto_model_plan,
)

AUTO_ROUTES = {
    "nf-auto-rnn": "AutoRNN",
    "nf-auto-lstm": "AutoLSTM",
    "nf-auto-gru": "AutoGRU",
    "nf-auto-tcn": "AutoTCN",
}


class AutoSeriesRuntime:
    """Train-local validation, explicit backend, single trial worker.

    The outer isolated runner must enforce process cleanup and hard time limits.
    Ray remains opt-in; this adapter does not start or stop a shared Ray cluster.
    """

    def __init__(
        self,
        model_id: str,
        revision: str,
        *,
        backend: Literal["optuna", "ray"] = "optuna",
        trials: int = 2,
        max_steps: int = 20,
        input_size: int = 16,
        validation_size: int = 4,
    ):
        if model_id not in AUTO_ROUTES or backend not in {"optuna", "ray"}:
            raise ValueError("unsupported AutoModel route")
        for value, minimum, maximum in (
            (trials, 2, 12),
            (max_steps, 1, 200),
            (input_size, 4, 256),
            (validation_size, 2, 60),
        ):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError("invalid AutoModel budget")
        self.spec = get_model_spec(model_id)
        self.revision = revision
        self.backend = backend
        self.trials = trials
        self.max_steps = max_steps
        self.input_size = input_size
        self.validation_size = validation_size
        self._runtime: Any = None
        self._length = 0

    @property
    def parameter_hash(self) -> str:
        return canonical_sha256(
            {
                "model": self.spec.model_id,
                "backend": self.backend,
                "trials": self.trials,
                "max_steps": self.max_steps,
                "input_size": self.input_size,
                "validation_size": self.validation_size,
                "search_space": "official-default-with-fixed-controls-v1",
                "parallel_trials": 1,
                "cpus": 1,
                "gpus": 0,
                "precision": "32-true",
                "refit_with_val": False,
            }
        )

    @property
    def environment_hash(self) -> str:
        return canonical_sha256(
            {
                name: version(name)
                for name in (
                    "numpy",
                    "pandas",
                    "torch",
                    "neuralforecast",
                    "pytorch-lightning",
                    self.backend,
                )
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
            self.spec.library != "neuralforecast_auto"
            or self.spec.class_name != AUTO_ROUTES[self.spec.model_id]
            or not self.spec.available
        ):
            raise ValueError("catalog route unavailable")
        from neuralforecast import NeuralForecast

        plan = resolve_auto_model_plan(
            AutoModelRequest(
                model_name=self.spec.class_name,
                h=1,
                backend=self.backend,
                cpus=1,
                gpus=0,
                parallel_trials=1,
                num_samples=self.trials,
                time_budget=manifest.wall_time_seconds,
                refit_with_val=False,
                precision="32-true",
                early_stop_patience_steps=-1,
                random_seed=manifest.seed,
                search_strategy="random",
                verbose=False,
            )
        )
        if "search_alg" not in plan.constructor_kwargs:
            raise ValueError("requested search backend unavailable")
        controls = dict(plan.default_config_overrides)
        controls.update(
            input_size=self.input_size,
            max_steps=self.max_steps,
            accelerator="cpu",
            devices=1,
            logger=False,
            enable_checkpointing=False,
            enable_progress_bar=False,
        )
        plan = replace(plan, default_config_overrides=controls)
        self._runtime = NeuralForecast(models=[construct_auto_model(plan)], freq=1)
        return RuntimeIdentity(
            self.revision,
            "cpu",
            self.environment_hash,
            self.parameter_hash,
        )

    def fit(self, history: NDArray[np.float64]) -> None:
        if self._runtime is None or len(history) <= self.input_size + self.validation_size:
            raise ValueError("insufficient training history for inner validation")
        frame = pd.DataFrame(
            {
                "unique_id": "series",
                "ds": np.arange(len(history)),
                "y": history,
            }
        )
        self._runtime.fit(df=frame, val_size=self.validation_size)
        self._length = len(history)

    def predict(self, horizon: int) -> NDArray[np.float64]:
        if self._runtime is None or not self._length or horizon != 1:
            raise ValueError("fitted one-step AutoModel required")
        frame = self._runtime.predict()
        if "unique_id" not in frame.columns:
            frame = frame.reset_index()
        columns = [c for c in frame.columns if c not in {"unique_id", "ds"}]
        if len(columns) != 1 or len(frame) != 1:
            raise ValueError("unexpected AutoModel prediction schema")
        if frame["unique_id"].tolist() != ["series"] or frame["ds"].tolist() != [self._length]:
            raise ValueError("unexpected forecast identity")
        return frame[columns[0]].to_numpy(dtype=np.float64)

    def unload(self) -> None:
        self._runtime = None
        self._length = 0
