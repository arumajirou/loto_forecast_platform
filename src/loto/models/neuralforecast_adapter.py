"""Validated planning layer for NeuralForecast AutoModels.

Plan resolution is dependency-light. Heavy optional imports occur only when an
actual model is constructed, allowing catalog and configuration tests on CPU-only
hosts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from .neuralforecast_search_policy import SearchBackend, SearchPolicyDecision, SearchStrategy
from .neuralforecast_search_space import (
    SearchSpaceCompleteness,
    SearchSpaceProfile,
    profile_fixed_config,
    profile_ray_config,
    profile_runtime_model_config,
    unavailable_search_space_profile,
)

SUPPORTED_BACKENDS = {"optuna", "ray"}
MODELS_REQUIRING_N_SERIES = {
    "AutoTSMixer",
    "AutoTSMixerx",
    "AutoTimeMixer",
    "AutoRMoK",
    "AutoSOFTS",
    "AutoSOFTSSharp",
    "AutoXLinear",
    "AutoStemGNN",
    "AutoMLPMultivariate",
    "AutoiTransformer",
    "AutoTimeXer",
}
FFT_MODELS = {"AutoTimesNet", "AutoFEDformer"}


@dataclass(frozen=True)
class AutoModelRequest:
    model_name: str
    h: int
    config: dict[str, Any] | None = None
    backend: Literal["optuna", "ray"] | None = None
    cpus: int = 4
    gpus: int = 0
    parallel_trials: int = 1
    num_samples: int = 10
    time_budget: int | None = None
    refit_with_val: bool = False
    precision: str = "32-true"
    early_stop_patience_steps: int | None = None
    n_series: int | None = None
    random_seed: int = 42
    search_strategy: Literal["auto", "random", "tpe", "cmaes"] = "auto"
    verbose: bool = True


@dataclass(frozen=True)
class AutoModelPlan:
    model_name: str
    backend: str
    config: dict[str, Any]
    constructor_kwargs: dict[str, Any]
    precision: str
    adjustments: tuple[str, ...] = field(default_factory=tuple)
    search_algorithm: str = "library_default"
    ray_options: dict[str, Any] | None = None
    optuna_options: dict[str, Any] | None = None
    default_config_overrides: dict[str, Any] = field(default_factory=dict)
    search_policy: SearchPolicyDecision | None = None
    search_space_profile: SearchSpaceProfile | None = None


def choose_backend(*, gpus: int, cpus: int, requested: str | None, parallel_trials: int = 1) -> str:
    if requested is not None:
        if requested not in SUPPORTED_BACKENDS:
            raise ValueError(f"unsupported backend: {requested}")
        return requested
    if gpus == 0 and parallel_trials >= 4 and cpus >= parallel_trials:
        return "ray"
    return "optuna"


def _build_search_algorithm(backend: str, strategy: str, *, seed: int, num_samples: int):
    """Return ``(sampler_or_None, stable_name)``.

    Constitution principle II: the previous implementation wrapped the whole body in
    ``except Exception: return None, "library_default"``. That swallowed genuine bugs
    (a typo in a sampler name, a version incompatibility, a bad seed type) and reported them
    as an intentional fallback, and it made the test suite's verdict depend on whether optuna
    happened to be installed.

    Only ``ImportError`` is a legitimate fallback -- it means the optional package is absent,
    which is a declared state. Every other exception propagates.
    """
    if backend not in SUPPORTED_BACKENDS:
        raise ValueError(f"unsupported backend: {backend}")
    if strategy not in ("auto", "random", "tpe", "cmaes"):
        raise ValueError(f"unsupported search strategy: {strategy}")

    if backend == "optuna":
        try:
            import optuna
        except ImportError:
            return None, "library_default(optuna_absent)"
        selected = strategy
        if selected == "auto":
            selected = "random" if num_samples < 10 else "tpe"
        if selected == "random":
            return optuna.samplers.RandomSampler(seed=seed), "RandomSampler"
        if selected == "cmaes":
            return optuna.samplers.CmaEsSampler(seed=seed), "CmaEsSampler"
        return (
            optuna.samplers.TPESampler(seed=seed, multivariate=True),
            "TPESampler(multivariate=True)",
        )

    if num_samples < 10 or strategy == "random":
        try:
            from ray.tune.search.basic_variant import BasicVariantGenerator
        except ImportError:
            return None, "library_default(ray_absent)"
        return BasicVariantGenerator(random_state=seed), "BasicVariantGenerator"
    try:
        from ray.tune.search.optuna import OptunaSearch
    except ImportError:
        return None, "library_default(ray_absent)"
    return OptunaSearch(seed=seed), "Ray OptunaSearch"


def _describe_search_policy(
    search_alg: Any,
    search_name: str,
    *,
    backend: str,
    strategy: str,
    seed: int,
    num_samples: int,
    model_name: str,
) -> SearchPolicyDecision | None:
    """Record the search algorithm this adapter really built, without changing it.

    The evidence is read from the instantiated object, so a request that was served by a
    different algorithm (for example ``cmaes`` on Ray) is visible as a substitution.
    """

    if num_samples < 1:
        return None
    requested = SearchStrategy(strategy)
    reasons = ["AUTO_STRATEGY" if requested is SearchStrategy.AUTO else "EXPLICIT_STRATEGY"]
    if search_alg is None:
        module = "optuna.samplers" if backend == "optuna" else "ray.tune.search"
        return SearchPolicyDecision(
            model_name=model_name,
            backend=SearchBackend(backend),
            requested_strategy=requested,
            resolved_strategy=requested,
            algorithm_name="library_default",
            algorithm_module=module,
            effective_algorithm_name="library_default",
            search_seed=seed,
            num_samples=num_samples,
            reason_codes=tuple(reasons),
            fallback_used=True,
            fallback_reason=search_name,
        )

    algorithm_name = type(search_alg).__name__
    resolved, module, kwargs = {
        "RandomSampler": (SearchStrategy.RANDOM, "optuna.samplers", {"seed": seed}),
        "CmaEsSampler": (SearchStrategy.CMAES, "optuna.samplers", {"seed": seed}),
        "TPESampler": (
            SearchStrategy.TPE,
            "optuna.samplers",
            {"seed": seed, "multivariate": True},
        ),
        "BasicVariantGenerator": (
            SearchStrategy.RANDOM,
            "ray.tune.search.basic_variant",
            {"random_state": seed},
        ),
        "OptunaSearch": (SearchStrategy.TPE, "ray.tune.search.optuna", {"seed": seed}),
    }[algorithm_name]
    if requested is not SearchStrategy.AUTO and resolved is not requested:
        reasons.append("REQUESTED_STRATEGY_SUBSTITUTED")
    return SearchPolicyDecision(
        model_name=model_name,
        backend=SearchBackend(backend),
        requested_strategy=requested,
        resolved_strategy=resolved,
        algorithm_name=algorithm_name,
        algorithm_module=module,
        algorithm_kwargs=kwargs,
        effective_algorithm_name=algorithm_name,
        search_seed=seed,
        num_samples=num_samples,
        reason_codes=tuple(reasons),
    )


def _merge_default_config_overrides(
    default_config: Any,
    overrides: dict[str, Any],
) -> Any:
    """Overlay fixed experiment controls without discarding the official search space."""

    if not overrides:
        return default_config
    frozen = dict(overrides)
    if isinstance(default_config, dict):
        merged = dict(default_config)
        merged.update(frozen)
        return merged
    if callable(default_config):

        def merged_config(trial: Any, base=default_config, fixed=frozen) -> dict[str, Any]:
            resolved = dict(base(trial))
            resolved.update(fixed)
            return resolved

        return merged_config
    raise TypeError(
        "NeuralForecast get_default_config must return a mapping or callable, "
        f"got {type(default_config).__name__}"
    )


def resolve_auto_model_plan(request: AutoModelRequest) -> AutoModelPlan:
    if request.h < 1:
        raise ValueError("h must be >= 1")
    if request.model_name in MODELS_REQUIRING_N_SERIES and request.n_series is None:
        raise ValueError(f"{request.model_name} requires n_series")
    backend = choose_backend(
        gpus=request.gpus,
        cpus=request.cpus,
        requested=request.backend,
        parallel_trials=request.parallel_trials,
    )

    user_config = dict(request.config or {})
    adjustments: list[str] = []
    for key in ("num_workers_loader", "num_workers"):
        if key in user_config:
            user_config.pop(key)
            adjustments.append(f"removed_unsupported_{key}")
    custom_config = bool(user_config)

    precision = str(user_config.get("precision", request.precision))
    if request.model_name in FFT_MODELS and precision in {"16", "16-mixed", "bf16", "bf16-mixed"}:
        precision = "32-true"
        adjustments.append("precision_adjusted_for_fft")

    model_seed = int(user_config.get("random_seed", request.random_seed))
    fixed_controls: dict[str, Any] = {
        "random_seed": model_seed,
        "precision": precision,
    }
    if request.early_stop_patience_steps is not None:
        fixed_controls["early_stop_patience_steps"] = int(request.early_stop_patience_steps)

    # Explicit model-config values have the highest precedence. The generic CLI controls
    # then fill missing seed/precision values. When no explicit model config was supplied,
    # these controls are merged into NeuralForecast's official per-model default search
    # space at construction time instead of replacing that search space with a tiny dict.
    config = dict(user_config)
    for key, value in fixed_controls.items():
        config.setdefault(key, value)

    search_alg, search_name = _build_search_algorithm(
        backend, request.search_strategy, seed=request.random_seed, num_samples=request.num_samples
    )
    constructor_kwargs: dict[str, Any] = {
        "h": request.h,
        "config": None,
        "backend": backend,
        "num_samples": request.num_samples,
        "time_budget": request.time_budget,
        "refit_with_val": request.refit_with_val,
        # NeuralForecast 3.2.0 rejects the legacy cpus/gpus arguments in
        # BaseAuto. Ray resources are materialized lazily as RayOptions by
        # construct_auto_model; Optuna resources are bounded by the outer queue.
        "verbose": request.verbose,
        "alias": f"{request.model_name}-{backend}",
    }
    needs_n_series = request.model_name in MODELS_REQUIRING_N_SERIES
    if needs_n_series and request.n_series is not None:
        resolved_n_series = int(request.n_series)
        constructor_kwargs["n_series"] = resolved_n_series
        if custom_config:
            config.setdefault("n_series", resolved_n_series)

    default_config_overrides: dict[str, Any] = {}
    if custom_config:
        if backend == "optuna":
            frozen_config = dict(config)
            constructor_kwargs["config"] = lambda _trial, c=frozen_config: dict(c)
            adjustments.append("fixed_optuna_config")
        else:
            constructor_kwargs["config"] = dict(config)
    else:
        default_config_overrides = dict(config)
        adjustments.append("official_default_search_space_with_fixed_controls")

    if not custom_config:
        search_space_profile = unavailable_search_space_profile(
            backend=backend,
            model_name=request.model_name,
            reason=(
                "official default search space is delegated to the installed NeuralForecast runtime"
            ),
        )
    elif backend == "ray":
        # A Ray config may mix constants with tune domains, so inspect each value.
        search_space_profile = profile_ray_config(config, model_name=request.model_name)
    else:
        search_space_profile = profile_fixed_config(
            config, backend=backend, model_name=request.model_name
        )

    if search_alg is not None:
        constructor_kwargs["search_alg"] = search_alg
    return AutoModelPlan(
        model_name=request.model_name,
        backend=backend,
        config=config,
        constructor_kwargs=constructor_kwargs,
        precision=precision,
        adjustments=tuple(adjustments),
        search_algorithm=search_name,
        ray_options={"cpus": request.cpus, "gpus": request.gpus} if backend == "ray" else None,
        optuna_options={"study_kwargs": {"n_jobs": request.parallel_trials}}
        if backend == "optuna" and request.parallel_trials > 1
        else None,
        default_config_overrides=default_config_overrides,
        search_policy=_describe_search_policy(
            search_alg,
            search_name,
            backend=backend,
            strategy=request.search_strategy,
            seed=request.random_seed,
            num_samples=request.num_samples,
            model_name=request.model_name,
        ),
        search_space_profile=search_space_profile,
    )


def construct_auto_model(plan: AutoModelPlan):
    try:
        import neuralforecast.auto as nf_auto
    except ImportError as exc:
        raise RuntimeError("neuralforecast is not installed; install the full extra") from exc
    cls = getattr(nf_auto, plan.model_name, None)
    if cls is None:
        raise ValueError(f"NeuralForecast does not expose {plan.model_name}")
    kwargs = dict(plan.constructor_kwargs)

    if kwargs.get("config") is None and plan.default_config_overrides:
        get_default_config = getattr(cls, "get_default_config", None)
        if not callable(get_default_config):
            raise ValueError(f"NeuralForecast {plan.model_name} does not expose get_default_config")
        default_kwargs: dict[str, Any] = {"h": kwargs["h"], "backend": plan.backend}
        if "n_series" in kwargs:
            default_kwargs["n_series"] = kwargs["n_series"]
        default_config = get_default_config(**default_kwargs)
        kwargs["config"] = _merge_default_config_overrides(
            default_config,
            plan.default_config_overrides,
        )

    if plan.ray_options is not None:
        ray_options_cls = getattr(nf_auto, "RayOptions", None)
        if ray_options_cls is None:
            raise ValueError("NeuralForecast does not expose RayOptions")
        kwargs["ray_options"] = ray_options_cls(**plan.ray_options)
    if plan.optuna_options is not None:
        optuna_options_cls = getattr(nf_auto, "OptunaOptions", None)
        if optuna_options_cls is None:
            raise ValueError("NeuralForecast does not expose OptunaOptions")
        kwargs["optuna_options"] = optuna_options_cls(**plan.optuna_options)
    model = cls(**kwargs)

    # Attach evidence only; neither attribute influences search or training.
    if plan.search_policy is not None:
        model.search_policy_decision = plan.search_policy.model_dump(mode="json")
    profile = plan.search_space_profile
    if profile is None or profile.completeness is SearchSpaceCompleteness.UNAVAILABLE:
        profile = profile_runtime_model_config(
            model,
            backend=plan.backend,
            model_name=plan.model_name,
            fallback=profile,
        )
    model.search_space_profile = profile.model_dump(mode="json")
    return model
