from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from loto.features.registry import FeatureRegistry
from loto.features.tsfm_embedding import (
    EmbeddingIdentity,
    ProviderOutput,
    TSFMEmbeddingAdapter,
)

IDENTITY = EmbeddingIdentity("fixture/model", "a" * 40, "cpu", 2, "fixture-v1")


class FixtureProvider:
    def encode(self, history: np.ndarray) -> ProviderOutput:
        return ProviderOutput(np.array([history.mean(), history[-1]]), IDENTITY, True, True)


def test_embedding_uses_only_causal_window() -> None:
    adapter = TSFMEmbeddingAdapter(IDENTITY, 4)
    series = np.arange(12, dtype=float)
    expected = adapter.encode(FixtureProvider(), series, target_index=8)
    series[8:] = np.nan
    np.testing.assert_array_equal(expected, [5.5, 7.0])
    np.testing.assert_array_equal(
        adapter.encode(FixtureProvider(), series, target_index=8), expected
    )


@pytest.mark.parametrize(
    "case",
    [
        "revision",
        "device",
        "model",
        "implementation",
        "fallback",
        "unfrozen",
        "shape",
        "nan",
        "inf",
        "dtype",
    ],
)
def test_invalid_provider_output(case: str) -> None:
    class BadProvider:
        def encode(self, history: np.ndarray) -> ProviderOutput:
            output = FixtureProvider().encode(history)
            if case == "revision":
                return replace(output, identity=replace(IDENTITY, revision="b" * 40))
            if case == "device":
                return replace(output, identity=replace(IDENTITY, device="cuda:0"))
            if case == "model":
                return replace(output, identity=replace(IDENTITY, model_id="other"))
            if case == "implementation":
                return replace(output, identity=replace(IDENTITY, implementation="other"))
            if case == "fallback":
                return replace(output, native_embedding=False)
            if case == "unfrozen":
                return replace(output, frozen=False)
            values = {
                "shape": np.ones((1, 2)),
                "nan": np.array([1.0, np.nan]),
                "inf": np.array([1.0, np.inf]),
                "dtype": np.array([1j, 2j]),
            }
            return replace(output, values=values[case])

    with pytest.raises(ValueError):
        TSFMEmbeddingAdapter(IDENTITY, 4).encode(BadProvider(), np.arange(12), target_index=8)


def test_short_window_rejected() -> None:
    with pytest.raises(ValueError, match="insufficient"):
        TSFMEmbeddingAdapter(IDENTITY, 4).encode(FixtureProvider(), np.arange(12), target_index=3)


def test_revision_must_be_pinned() -> None:
    with pytest.raises(ValueError, match="pinned"):
        replace(IDENTITY, revision="main")


def test_registry_tracks_adapter_contract() -> None:
    adapter = TSFMEmbeddingAdapter(IDENTITY, 4)
    registry = FeatureRegistry()
    adapter.register(registry)
    assert registry.names() == ("tsfm_embedding_0", "tsfm_embedding_1")
    assert registry.get("tsfm_embedding_0").version == adapter.revision
    assert adapter.revision != TSFMEmbeddingAdapter(IDENTITY, 5).revision


def test_provider_mutation_does_not_change_source() -> None:
    class MutatingProvider:
        def encode(self, history: np.ndarray) -> ProviderOutput:
            history[:] = 0
            return FixtureProvider().encode(history)

    series = np.arange(12, dtype=float)
    original = series.copy()
    TSFMEmbeddingAdapter(IDENTITY, 4).encode(MutatingProvider(), series, target_index=8)
    np.testing.assert_array_equal(series, original)
