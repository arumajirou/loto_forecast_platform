from __future__ import annotations

import pandas as pd
import pytest

from loto.features.point_in_time import point_in_time_join
from loto.features.registry import FeatureRegistry
from loto.features.spec import Availability, FeatureSpec
from loto.models.exogenous_adapters import (
    mlforecast_predict_kwargs,
    neuralforecast_payload,
    timesfm_covariates,
)
from loto.models.forecast_input import ForecastInput


def registry() -> FeatureRegistry:
    value = FeatureRegistry()
    value.register(FeatureSpec("freq", "float64", Availability.HISTORICAL, "features"))
    value.register(FeatureSpec("weekday", "int64", Availability.FUTURE_KNOWN, "calendar"))
    value.register(FeatureSpec("game", "string", Availability.STATIC, "contract"))
    return value


def test_manifest_hash_is_deterministic() -> None:
    assert registry().manifest()["feature_set_hash"] == registry().manifest()["feature_set_hash"]


def test_target_cannot_be_registered_as_feature() -> None:
    with pytest.raises(ValueError, match="target columns"):
        ForecastInput.build(
            history=pd.DataFrame({"selected": [0, 1]}),
            registry=registry_with_target(),
            target_columns=("selected",),
        )


def registry_with_target() -> FeatureRegistry:
    value = registry()
    value.register(FeatureSpec("selected", "int64", Availability.HISTORICAL, "bad"))
    return value


def test_point_in_time_join_never_uses_future() -> None:
    observations = pd.DataFrame({"id": [1, 1], "at": ["2026-01-02", "2026-01-04"]})
    features = pd.DataFrame(
        {"id": [1, 1], "known_at": ["2026-01-01", "2026-01-03"], "value": [10, 20]}
    )
    joined = point_in_time_join(
        observations, features, entity_keys=("id",), observation_time="at", feature_time="known_at"
    )
    assert joined["value"].tolist() == [10, 20]


def test_adapters_receive_real_exogenous_frames() -> None:
    future = pd.DataFrame({"weekday": [2]})
    historical = pd.DataFrame({"freq": [0.1, 0.2]})
    static = pd.DataFrame({"game": ["numbers3"]})
    inp = ForecastInput.build(
        history=pd.DataFrame({"y": [1, 2]}),
        registry=registry(),
        target_columns=("y",),
        historical_exogenous=historical,
        future_exogenous=future,
        static_exogenous=static,
    )
    payload = neuralforecast_payload(inp)
    assert payload.hist_exog_list == ("freq",)
    assert payload.futr_exog_list == ("weekday",)
    assert mlforecast_predict_kwargs(inp)["X_df"] is not None
    assert timesfm_covariates(inp)["dynamic_numerical_covariates"]["weekday"] == [2.0]


def test_registry_hash_tracks_feature_revision() -> None:
    value = registry()
    before = value.manifest()["feature_set_hash"]
    value.register(
        FeatureSpec(
            "freq",
            "float64",
            Availability.HISTORICAL,
            "features",
            version="v2",
            fit_required=True,
            available_at_rule="train_only",
        ),
        replace=True,
    )
    assert value.manifest()["feature_set_hash"] != before


@pytest.mark.parametrize("case", ["missing", "cycle", "forbidden", "historical"])
def test_registry_rejects_invalid_dependencies(case: str) -> None:
    value = FeatureRegistry()
    availability = Availability.HISTORICAL
    dependency = "b"
    if case == "cycle":
        value.register(FeatureSpec("b", "float64", availability, "test", dependencies=("a",)))
    elif case == "forbidden":
        value.register(FeatureSpec("b", "float64", Availability.FORBIDDEN, "test"))
    elif case == "historical":
        value.register(FeatureSpec("b", "float64", availability, "test"))
        availability = Availability.FUTURE_KNOWN
    value.register(FeatureSpec("a", "float64", availability, "test", dependencies=(dependency,)))
    with pytest.raises(ValueError):
        value.manifest()


def test_registry_rejects_duplicate_frame_columns() -> None:
    with pytest.raises(ValueError, match="duplicate feature"):
        registry().validate_frame(pd.DataFrame([[1, 2]], columns=["freq", "freq"]))


def strict_input(*, value: float = 2.0, case: str = "valid") -> ForecastInput:
    cutoff = pd.Timestamp("2025-01-03T00:00:00Z")
    evidence = pd.DataFrame(
        {
            "block": ["historical", "historical"],
            "row": [0, 1],
            "feature": ["freq", "freq"],
            "available_at": [cutoff, cutoff],
        }
    )
    history = pd.DataFrame({"y": [1, 2]})
    exog = pd.DataFrame({"freq": [1.0, value]})
    if case == "late":
        evidence.loc[0, "available_at"] = cutoff + pd.Timedelta(seconds=1)
    elif case == "missing":
        evidence = evidence.iloc[:1]
    elif case == "duplicate":
        evidence = pd.concat([evidence, evidence.iloc[:1]])
    elif case == "index":
        exog.index = [1, 2]
    elif case == "class":
        exog = exog.rename(columns={"freq": "weekday"})
    elif case == "unknown":
        exog = exog.rename(columns={"freq": "unknown"})
    elif case == "nan":
        exog.loc[0, "freq"] = float("nan")
    return ForecastInput.build(
        history=history,
        registry=registry(),
        target_columns=("y",),
        historical_exogenous=exog,
        cutoff_time=cutoff,
        strict=True,
        availability_evidence=evidence,
    )


def test_strict_input_attaches_actual_history_features() -> None:
    inp = strict_input()
    payload = neuralforecast_payload(inp)
    assert inp.feature_columns == ("freq",)
    assert payload.history_df["freq"].tolist() == [1.0, 2.0]
    assert "freq" not in inp.history
    assert inp.manifest()["strict"] is True


@pytest.mark.parametrize(
    "case", ["late", "missing", "duplicate", "index", "class", "unknown", "nan"]
)
def test_strict_input_rejects_invalid_exogenous(case: str) -> None:
    with pytest.raises(ValueError):
        strict_input(case=case)


def test_exogenous_hash_tracks_values() -> None:
    assert strict_input().exogenous_hash != strict_input(value=3.0).exogenous_hash


def test_strict_input_requires_evidence() -> None:
    with pytest.raises(ValueError, match="availability evidence"):
        ForecastInput.build(
            history=pd.DataFrame({"y": [1]}),
            registry=registry(),
            target_columns=("y",),
            historical_exogenous=pd.DataFrame({"freq": [1.0]}),
            cutoff_time=pd.Timestamp("2025-01-03T00:00:00Z"),
            strict=True,
        )
