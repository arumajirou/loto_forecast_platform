import sys
from types import ModuleType, SimpleNamespace

import pytest

from loto.models.neuralforecast_adapter import (
    AutoModelRequest,
    _describe_search_policy,
    choose_backend,
    construct_auto_model,
    resolve_auto_model_plan,
)
from loto.models.neuralforecast_search_space import SearchSpaceCompleteness


def test_backend_policy_uses_optuna_by_default_and_ray_for_cpu_parallelism():
    assert choose_backend(gpus=1, cpus=16, requested=None) == "optuna"
    assert choose_backend(gpus=0, cpus=16, requested=None, parallel_trials=8) == "ray"


def test_tsmixer_requires_n_series():
    with pytest.raises(ValueError):
        resolve_auto_model_plan(AutoModelRequest(model_name="AutoTSMixer", h=1, config={}))


def test_timesnet_fft_forces_full_precision():
    plan = resolve_auto_model_plan(
        AutoModelRequest(model_name="AutoTimesNet", h=1, precision="16-mixed", config={})
    )
    assert plan.precision == "32-true"
    assert "precision_adjusted_for_fft" in plan.adjustments


def test_early_stop_is_placed_inside_model_config_not_constructor_kwargs():
    plan = resolve_auto_model_plan(
        AutoModelRequest(model_name="AutoNHITS", h=1, early_stop_patience_steps=5, config={})
    )
    assert plan.config["early_stop_patience_steps"] == 5
    assert "early_stop_patience_steps" not in plan.constructor_kwargs


def test_default_plan_marks_runtime_search_space_unavailable():
    plan = resolve_auto_model_plan(AutoModelRequest(model_name="AutoNHITS", h=1, backend="optuna"))

    assert plan.search_space_profile is not None
    assert plan.search_space_profile.completeness is SearchSpaceCompleteness.UNAVAILABLE
    assert "delegated" in plan.search_space_profile.probe_errors[0]


def test_explicit_optuna_config_is_profiled_as_fixed():
    plan = resolve_auto_model_plan(
        AutoModelRequest(
            model_name="AutoNHITS",
            h=1,
            backend="optuna",
            config={"learning_rate": 1e-3, "max_steps": 100},
        )
    )

    profile = plan.search_space_profile
    assert profile is not None
    assert profile.completeness is SearchSpaceCompleteness.COMPLETE
    assert profile.tunable_count == 0
    # The two explicit values plus the seed and precision controls added by the adapter.
    assert {item["name"] for item in profile.dimensions} == {
        "learning_rate",
        "max_steps",
        "precision",
        "random_seed",
    }


def test_ray_config_domains_are_counted_as_tunable():
    domain = SimpleNamespace(categories=[8, 16, 32])
    plan = resolve_auto_model_plan(
        AutoModelRequest(model_name="AutoNHITS", h=1, backend="ray", config={"hidden_size": domain})
    )

    assert plan.search_space_profile is not None
    assert plan.search_space_profile.tunable_count == 1
    assert plan.constructor_kwargs["config"]["hidden_size"] is domain


def test_search_policy_evidence_matches_the_built_sampler():
    optuna = pytest.importorskip("optuna")
    plan = resolve_auto_model_plan(
        AutoModelRequest(
            model_name="AutoNHITS", h=1, backend="optuna", num_samples=10, random_seed=7
        )
    )

    assert isinstance(plan.constructor_kwargs["search_alg"], optuna.samplers.TPESampler)
    assert plan.search_algorithm == "TPESampler(multivariate=True)"
    assert plan.search_policy is not None
    assert plan.search_policy.effective_algorithm_name == "TPESampler"
    assert plan.search_policy.algorithm_kwargs == {"seed": 7, "multivariate": True}
    assert plan.search_policy.search_seed == 7
    assert plan.search_policy.fallback_used is False


@pytest.mark.parametrize(
    ("strategy", "algorithm", "resolved", "substituted"),
    [
        ("auto", "OptunaSearch", "tpe", False),
        ("tpe", "OptunaSearch", "tpe", False),
        ("cmaes", "OptunaSearch", "tpe", True),
        ("tpe", "BasicVariantGenerator", "random", True),
    ],
)
def test_search_policy_evidence_exposes_substitution(strategy, algorithm, resolved, substituted):
    decision = _describe_search_policy(
        type(algorithm, (), {})(),
        algorithm,
        backend="ray",
        strategy=strategy,
        seed=1,
        num_samples=10,
        model_name="AutoNHITS",
    )

    assert decision is not None
    assert decision.resolved_strategy == resolved
    assert ("REQUESTED_STRATEGY_SUBSTITUTED" in decision.reason_codes) is substituted


def test_search_policy_evidence_records_a_missing_dependency():
    decision = _describe_search_policy(
        None,
        "library_default(ray_absent)",
        backend="ray",
        strategy="auto",
        seed=1,
        num_samples=10,
        model_name="AutoNHITS",
    )

    assert decision is not None
    assert decision.fallback_used is True
    assert decision.fallback_reason == "library_default(ray_absent)"
    assert decision.effective_algorithm_name == "library_default"


def test_constructed_model_carries_runtime_search_evidence(monkeypatch):
    class FakeAuto:
        def __init__(self, **kwargs):
            self.config = kwargs["config"]

        @staticmethod
        def get_default_config(h, backend):
            return lambda trial: {
                "learning_rate": trial.suggest_loguniform("learning_rate", 1e-4, 1e-1)
            }

    package = ModuleType("neuralforecast")
    package.auto = ModuleType("neuralforecast.auto")
    package.auto.AutoNHITS = FakeAuto
    monkeypatch.setitem(sys.modules, "neuralforecast", package)
    monkeypatch.setitem(sys.modules, "neuralforecast.auto", package.auto)

    plan = resolve_auto_model_plan(AutoModelRequest(model_name="AutoNHITS", h=1, backend="optuna"))
    model = construct_auto_model(plan)

    assert model.search_space_profile["completeness"] == "PARTIAL"
    assert model.search_space_profile["tunable_count"] == 1
    assert model.search_policy_decision == plan.search_policy.model_dump(mode="json")
    assert model.search_space_profile["dimensions"][0]["log"] is True


def test_fixed_config_profile_survives_construction(monkeypatch):
    class FakeAuto:
        def __init__(self, **kwargs):
            self.config = kwargs["config"]

    package = ModuleType("neuralforecast")
    package.auto = ModuleType("neuralforecast.auto")
    package.auto.AutoNHITS = FakeAuto
    monkeypatch.setitem(sys.modules, "neuralforecast", package)
    monkeypatch.setitem(sys.modules, "neuralforecast.auto", package.auto)

    plan = resolve_auto_model_plan(
        AutoModelRequest(model_name="AutoNHITS", h=1, backend="optuna", config={"max_steps": 2})
    )
    model = construct_auto_model(plan)

    assert model.search_space_profile["completeness"] == "COMPLETE"
    assert model.search_space_profile["constant_count"] == 3
