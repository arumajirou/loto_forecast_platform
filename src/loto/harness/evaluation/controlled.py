"""OPC-08 controlled model/harness evaluation.

Baseline and candidate must run under identical protocol conditions (same
model revision axis, runtime, prompt/task set, permissions, context config
and resource conditions, except for the axis under test). Stochastic arms
require at least 3 repetitions; results report means with 95% confidence
intervals and every failure is preserved. A run claiming success without an
ACCEPT judge outcome is rejected as FALSE_SUCCESS. Effect axes (model-only,
harness-only, combined) are separated explicitly.
"""

from __future__ import annotations

import math
import statistics
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from ..errors import HarnessError

# Student-t two-sided 97.5% critical values for df = 2..30, then normal.
_T_TABLE = {
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
    11: 2.201,
    12: 2.179,
    13: 2.160,
    14: 2.145,
    15: 2.131,
    16: 2.120,
    17: 2.110,
    18: 2.101,
    19: 2.093,
    20: 2.086,
    21: 2.080,
    22: 2.074,
    23: 2.069,
    24: 2.064,
    25: 2.060,
    26: 2.056,
    27: 2.052,
    28: 2.048,
    29: 2.045,
    30: 2.042,
}
_MIN_REPETITIONS = 3


class EvaluationError(HarnessError):
    """Raised on protocol mismatch, incomplete runs or false success claims."""


class Arm(StrEnum):
    BASELINE = "baseline"
    CANDIDATE = "candidate"


class ProtocolSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    __test__ = False

    model_revision: str = Field(min_length=1)
    harness_revision: str = Field(min_length=1)
    runtime: str = Field(min_length=1)
    prompt_set_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    permissions: tuple[str, ...] = Field(default_factory=tuple)
    context_config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    resource_conditions: str = Field(min_length=1)


class SeedRun(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    __test__ = False

    arm: Arm
    seed: int
    metric: float
    judge_outcome: str | None = None
    success_claimed: bool = False
    failures: list[str] = Field(default_factory=list)


class ArmStats(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    __test__ = False

    n: int
    mean: float
    std: float
    ci_low: float
    ci_high: float


class EvaluationReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    __test__ = False

    arm_stats: dict[Arm, ArmStats]
    effect_axis: str
    all_failures: list[str]


class ControlledEvaluation:
    def __init__(self, baseline: ProtocolSpec, candidate: ProtocolSpec) -> None:
        self._baseline = baseline
        self._candidate = candidate

    def validate(self) -> None:
        b, c = self._baseline, self._candidate
        differing = [
            name for name in ProtocolSpec.model_fields if getattr(b, name) != getattr(c, name)
        ]
        allowed = {"model_revision", "harness_revision"}
        bad = [name for name in differing if name not in allowed]
        if not differing:
            raise EvaluationError("VACUOUS_COMPARISON: protocols are identical")
        if bad:
            raise EvaluationError(f"PROTOCOL_MISMATCH: non-test axes differ: {bad}")

    def effect_axis(self) -> str:
        self.validate()
        model_changed = self._baseline.model_revision != self._candidate.model_revision
        harness_changed = self._baseline.harness_revision != self._candidate.harness_revision
        if model_changed and harness_changed:
            return "combined"
        return "model-only" if model_changed else "harness-only"

    def evaluate(self, runs: list[SeedRun]) -> EvaluationReport:
        self.validate()
        failures: list[str] = []
        by_arm: dict[Arm, list[SeedRun]] = {Arm.BASELINE: [], Arm.CANDIDATE: []}
        for item in runs:
            if item.success_claimed and item.judge_outcome != "ACCEPT":
                raise EvaluationError(
                    f"FALSE_SUCCESS: seed {item.seed} claims success without judge ACCEPT"
                )
            if item.metric < 0 or not math.isfinite(item.metric):
                raise EvaluationError(f"INVALID_METRIC: seed {item.seed}")
            by_arm[item.arm].append(item)
            failures.extend(f"[{item.arm.value}:{item.seed}] {f}" for f in item.failures)
        stats: dict[Arm, ArmStats] = {}
        for arm, items in by_arm.items():
            if len(items) < _MIN_REPETITIONS:
                raise EvaluationError(
                    f"INSUFFICIENT_REPETITIONS: {arm.value} has {len(items)} < {_MIN_REPETITIONS}"
                )
            values = [item.metric for item in items]
            mean = statistics.fmean(values)
            std = statistics.stdev(values) if len(values) > 1 else 0.0
            t = _T_TABLE.get(len(values) - 1, 1.960)
            half = t * std / math.sqrt(len(values))
            stats[arm] = ArmStats(
                n=len(values),
                mean=mean,
                std=std,
                ci_low=mean - half,
                ci_high=mean + half,
            )
        return EvaluationReport(
            arm_stats=stats,
            effect_axis=self.effect_axis(),
            all_failures=failures,
        )
