"""Strict boundary for frozen, revision-pinned TSFM embedding providers.

Provider implementations must report actual loaded identity and native embedding
output; forecast-derived fallback, padding and truncation are not embeddings.
GPU providers must be invoked under the shared GPU lease by the caller.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from loto.features.causal_window import _prefix
from loto.features.hash import stable_hash
from loto.features.registry import FeatureRegistry
from loto.features.spec import Availability, FeatureSpec


@dataclass(frozen=True)
class EmbeddingIdentity:
    model_id: str
    revision: str
    device: str
    dimensions: int
    implementation: str

    def __post_init__(self) -> None:
        if not self.model_id.strip() or not self.implementation.strip():
            raise ValueError("missing embedding provider identity")
        if not re.fullmatch(r"[0-9a-f]{40}", self.revision):
            raise ValueError("expected pinned model commit revision")
        if not re.fullmatch(r"cpu|cuda:[0-9]+", self.device):
            raise ValueError("invalid explicit device")
        if type(self.dimensions) is not int or self.dimensions < 1:
            raise ValueError("invalid embedding dimensions")


@dataclass(frozen=True)
class ProviderOutput:
    values: np.ndarray
    identity: EmbeddingIdentity
    native_embedding: bool
    frozen: bool


class EmbeddingProvider(Protocol):
    def encode(self, history: np.ndarray) -> ProviderOutput: ...


@dataclass(frozen=True)
class TSFMEmbeddingAdapter:
    identity: EmbeddingIdentity
    window: int

    def __post_init__(self) -> None:
        if type(self.window) is not int or self.window < 2:
            raise ValueError("invalid embedding context window")

    @property
    def revision(self) -> str:
        return stable_hash(
            {
                "algorithm": "strict-tsfm-boundary-v1",
                "model": self.identity.model_id,
                "revision": self.identity.revision,
                "device": self.identity.device,
                "dimensions": self.identity.dimensions,
                "implementation": self.identity.implementation,
                "window": self.window,
            }
        )

    def encode(
        self,
        provider: EmbeddingProvider,
        values: np.ndarray,
        *,
        target_index: int,
    ) -> np.ndarray:
        history = _prefix(values, target_index)
        if len(history) < self.window:
            raise ValueError("insufficient embedding history")
        # Copy the causal window so provider mutation cannot alter source data.
        output = provider.encode(history[-self.window :].copy())
        if output.identity != self.identity:
            raise ValueError("loaded model identity mismatch")
        if output.native_embedding is not True or output.frozen is not True:
            raise ValueError("native frozen embedding required; fallback rejected")
        raw = np.asarray(output.values)
        if raw.dtype.kind not in "fiu" or raw.shape != (self.identity.dimensions,):
            raise ValueError("invalid native embedding shape or dtype")
        with np.errstate(over="ignore", invalid="ignore"):
            embedding = raw.astype(np.float64, copy=True)
        if not np.isfinite(embedding).all():
            raise ValueError("nonfinite native embedding")
        return embedding

    def register(self, registry: FeatureRegistry) -> None:
        for index in range(self.identity.dimensions):
            registry.register(
                FeatureSpec(
                    f"tsfm_embedding_{index}",
                    "float64",
                    Availability.HISTORICAL,
                    self.identity.model_id,
                    version=self.revision,
                    fit_required=False,
                    available_at_rule="strictly_before_target_index",
                )
            )
