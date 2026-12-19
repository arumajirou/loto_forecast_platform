"""OPC-08 controlled model/harness evaluation tests (TDD, written first)."""

from __future__ import annotations

import pytest

from loto.harness.evaluation.controlled import (
    Arm,
    ControlledEvaluation,
    EvaluationError,
    ProtocolSpec,
    SeedRun,
)

SHA = "a" * 64


def protocol(model: str = "model-v1", harness: str = "harness-v1", **overrides) -> ProtocolSpec:
    fields: dict = {
        "model_revision": model,
        "harness_revision": harness,
        "runtime": "python-3.13/cpu",
        "prompt_set_sha256": SHA,
        "permissions": ("read", "execute"),
        "context_config_sha256": SHA,
        "resource_conditions": "cpu<=8,gpu=0",
    }
    fields.update(overrides)
    return ProtocolSpec.model_validate(fields)


def run(arm: Arm, seed: int, metric: float = 0.5, **overrides) -> SeedRun:
    fields: dict = {
        "arm": arm,
        "seed": seed,
        "metric": metric,
        "judge_outcome": "ACCEPT",
        "failures": [],
    }
    fields.update(overrides)
    return SeedRun.model_validate(fields)


def complete_runs() -> list[SeedRun]:
    return [
        run(Arm.BASELINE, 1, 0.4),
        run(Arm.BASELINE, 2, 0.5),
        run(Arm.BASELINE, 3, 0.6),
        run(Arm.CANDIDATE, 1, 0.7),
        run(Arm.CANDIDATE, 2, 0.8),
        run(Arm.CANDIDATE, 3, 0.9),
    ]


def test_protocol_mismatch_refusal() -> None:
    with pytest.raises(EvaluationError) as exc:
        ControlledEvaluation(protocol(), protocol(runtime="python-3.13/gpu")).validate()
    assert "PROTOCOL_MISMATCH" in str(exc.value)


def test_insufficient_repetitions() -> None:
    runs = complete_runs()[:4]  # baseline has 3, candidate only 1
    with pytest.raises(EvaluationError) as exc:
        ControlledEvaluation(protocol("model-v1"), protocol("model-v2")).evaluate(runs)
    assert "INSUFFICIENT_REPETITIONS" in str(exc.value)


def test_seed_aggregation_and_failure_reporting() -> None:
    runs = complete_runs()
    runs.append(run(Arm.BASELINE, 4, 0.1, judge_outcome="REJECT", failures=["leakage"]))
    report = ControlledEvaluation(protocol("model-v1"), protocol("model-v2")).evaluate(runs)
    baseline = report.arm_stats[Arm.BASELINE]
    assert baseline.n == 4
    assert baseline.mean == pytest.approx(0.4)
    assert baseline.ci_low <= baseline.mean <= baseline.ci_high
    assert any("leakage" in failure for failure in report.all_failures)


def test_false_success_negative_control() -> None:
    runs = complete_runs()
    runs[0] = run(Arm.BASELINE, 1, 0.4, success_claimed=True, judge_outcome=None)
    with pytest.raises(EvaluationError) as exc:
        ControlledEvaluation(protocol("model-v1"), protocol("model-v2")).evaluate(runs)
    assert "FALSE_SUCCESS" in str(exc.value)


def test_effect_separation_axes() -> None:
    # model-only change
    ev = ControlledEvaluation(protocol("model-v1"), protocol("model-v2"))
    assert ev.effect_axis() == "model-only"
    # harness-only change
    ev = ControlledEvaluation(protocol(harness="h1"), protocol(harness="h2"))
    assert ev.effect_axis() == "harness-only"
    # combined change
    ev = ControlledEvaluation(protocol("m1", "h1"), protocol("m2", "h2"))
    assert ev.effect_axis() == "combined"


def test_identical_protocols_vacuous() -> None:
    with pytest.raises(EvaluationError) as exc:
        ControlledEvaluation(protocol(), protocol()).effect_axis()
    assert "VACUOUS" in str(exc.value)
