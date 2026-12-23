"""Train-only nearest-window reference retrieval for one numeric series."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from loto.features.causal_window import _prefix
from loto.features.hash import stable_hash
from loto.features.registry import FeatureRegistry
from loto.features.spec import Availability, FeatureSpec


@dataclass(frozen=True)
class RetrievalResult:
    successor_indices: tuple[int, ...]
    distances: tuple[float, ...]
    features: dict[str, float]


@dataclass(frozen=True)
class FoldWindowRetrieval:
    series_id: str
    fold_id: str
    train_end: int
    window: int
    neighbors: int
    train_hash: str

    @classmethod
    def fit(
        cls,
        values: np.ndarray,
        *,
        series_id: str,
        fold_id: str,
        train_end: int,
        window: int = 16,
        neighbors: int = 5,
    ) -> FoldWindowRetrieval:
        if not series_id.strip() or not fold_id.strip():
            raise ValueError("missing series or fold identity")
        if type(window) is not int or window < 2:
            raise ValueError("invalid retrieval window")
        if type(neighbors) is not int or neighbors < 1:
            raise ValueError("invalid neighbor count")
        train = _prefix(values, train_end)
        # At the first holdout origin, exclude the query window and every
        # candidate whose successor overlaps that window.
        if train_end - 2 * window < neighbors:
            raise ValueError("insufficient disjoint training neighbors")
        return cls(series_id, fold_id, train_end, window, neighbors, stable_hash(train.tolist()))

    @property
    def revision(self) -> str:
        return stable_hash(
            {
                "algorithm": "raw-rms-disjoint-retrieval-v1",
                "series": self.series_id,
                "fold": self.fold_id,
                "train_end": self.train_end,
                "window": self.window,
                "neighbors": self.neighbors,
                "train_hash": self.train_hash,
            }
        )

    def query(
        self,
        values: np.ndarray,
        *,
        series_id: str,
        fold_id: str,
        target_index: int,
    ) -> RetrievalResult:
        if (series_id, fold_id) != (self.series_id, self.fold_id):
            raise ValueError("series or fold mismatch")
        if target_index < self.train_end:
            raise ValueError("target precedes training cutoff")
        prefix = _prefix(values, target_index)
        train = prefix[: self.train_end]
        if stable_hash(train.tolist()) != self.train_hash:
            raise ValueError("training prefix changed")
        query_start = target_index - self.window
        limit = min(self.train_end, query_start)
        # Successor index j must be strictly before both limits.
        successors = np.arange(self.window, limit)
        if len(successors) < self.neighbors:
            raise ValueError("insufficient disjoint training neighbors")
        candidates = np.lib.stride_tricks.sliding_window_view(train[:limit], self.window)[:-1]
        query = prefix[query_start:target_index]
        with np.errstate(over="raise", invalid="raise"):
            distances = np.sqrt(np.mean((candidates - query) ** 2, axis=1))
            # Stable tie break: earliest successor index.
            chosen = np.argsort(distances, kind="stable")[: self.neighbors]
            labels = train[successors[chosen]]
            nearest = distances[chosen]
            features = {
                "retrieval_next_mean": float(labels.mean()),
                "retrieval_next_std": float(labels.std()),
                "retrieval_next_median": float(np.median(labels)),
                "retrieval_distance_min": float(nearest.min()),
                "retrieval_distance_mean": float(nearest.mean()),
            }
        if not np.isfinite(distances).all() or not np.isfinite(list(features.values())).all():
            raise ValueError("nonfinite retrieval result")
        return RetrievalResult(
            tuple(int(i) for i in successors[chosen]),
            tuple(float(d) for d in nearest),
            features,
        )

    def register(self, registry: FeatureRegistry) -> None:
        for name in (
            "retrieval_next_mean",
            "retrieval_next_std",
            "retrieval_next_median",
            "retrieval_distance_min",
            "retrieval_distance_mean",
        ):
            registry.register(
                FeatureSpec(
                    name,
                    "float64",
                    Availability.HISTORICAL,
                    "window_retrieval",
                    version=self.revision,
                    fit_required=True,
                    available_at_rule="train_successor_strictly_before_query_window",
                )
            )
