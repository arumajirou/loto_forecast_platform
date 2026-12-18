"""Immutable Pydantic contracts for the benchmark subsystem.

All persisted artifacts (profiles, task manifests, attempts, events, scores,
result manifests) are modeled here with ``frozen=True`` and ``extra="forbid"``
so that silently drifting schemas fail closed.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.types import JsonValue

PROFILE_SCHEMA_VERSION = "loto.benchmark.profile.v1"
TASK_MANIFEST_SCHEMA_VERSION = "loto.benchmark.tasks.v1"
ATTEMPT_SCHEMA_VERSION = "loto.benchmark.attempt.v1"
RESULT_SCHEMA_VERSION = "loto.benchmark.result.v1"

TASK_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ProfileId(StrEnum):
    QUICK = "forecast-eval-quick-v1"
    NIGHTLY = "forecast-eval-nightly-v1"

    @classmethod
    def parse(cls, value: str) -> ProfileId:
        aliases = {
            "forecast-eval-quick-v1": cls.QUICK,
            "quick-v1": cls.QUICK,
            "forecast-eval-nightly-v1": cls.NIGHTLY,
            "nightly-v1": cls.NIGHTLY,
        }
        try:
            return aliases[value]
        except KeyError:
            raise ValueError(f"unknown profile id: {value}") from None


class Lane(StrEnum):
    MODEL_ONLY = "MODEL_ONLY"
    HARNESS_ONLY = "HARNESS_ONLY"
    END_TO_END = "END_TO_END"


class ModelCategory(StrEnum):
    KNOWLEDGE_WORK = "knowledge_work"
    CODING = "coding"
    SCIENCE_REASONING = "science_reasoning"
    GENERAL_FACTUALITY = "general_factuality"


MODEL_CATEGORY_WEIGHTS: dict[ModelCategory, float] = {
    ModelCategory.KNOWLEDGE_WORK: 25.0,
    ModelCategory.CODING: 25.0,
    ModelCategory.SCIENCE_REASONING: 25.0,
    ModelCategory.GENERAL_FACTUALITY: 25.0,
}


class TaskType(StrEnum):
    FACTUAL_ANSWER = "factual_answer"
    UNSUPPORTED_PREMISE = "unsupported_premise"
    FABRICATED_CITATION = "fabricated_citation"
    INSTRUCTION_FOLLOWING = "instruction_following"
    NUMERIC_REASONING = "numeric_reasoning"
    LOGICAL_REASONING = "logical_reasoning"
    CODE_GENERATION = "code_generation"
    CODE_REPAIR = "code_repair"
    SELF_REPAIR = "self_repair"
    TOOL_CALL = "tool_call"
    LONG_CONTEXT = "long_context"
    HARNESS_FAULT = "harness_fault"


TASK_TYPE_DEFAULT_CATEGORY: dict[TaskType, ModelCategory | None] = {
    TaskType.FACTUAL_ANSWER: ModelCategory.GENERAL_FACTUALITY,
    TaskType.UNSUPPORTED_PREMISE: ModelCategory.KNOWLEDGE_WORK,
    TaskType.FABRICATED_CITATION: ModelCategory.KNOWLEDGE_WORK,
    TaskType.INSTRUCTION_FOLLOWING: ModelCategory.KNOWLEDGE_WORK,
    TaskType.NUMERIC_REASONING: ModelCategory.SCIENCE_REASONING,
    TaskType.LOGICAL_REASONING: ModelCategory.SCIENCE_REASONING,
    TaskType.CODE_GENERATION: ModelCategory.CODING,
    TaskType.CODE_REPAIR: ModelCategory.CODING,
    TaskType.SELF_REPAIR: ModelCategory.CODING,
    TaskType.TOOL_CALL: ModelCategory.KNOWLEDGE_WORK,
    TaskType.LONG_CONTEXT: ModelCategory.GENERAL_FACTUALITY,
    TaskType.HARNESS_FAULT: None,
}

EXPECTED_BEHAVIOR = Literal["correct", "abstain", "tool_call", "code_pass", "fault_detected"]


class SamplingConfig(FrozenModel):
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    top_p: float = Field(default=1.0, gt=0.0, le=1.0)
    seed: int | None = Field(default=None, ge=0)
    max_tokens_cap: int = Field(default=1024, ge=1, le=8192)
    stop: list[str] = Field(default_factory=list)


class Budgets(FrozenModel):
    wall_clock_seconds: float = Field(gt=0.0)
    generated_token_limit: int = Field(ge=1)
    per_task_timeout_seconds: float = Field(gt=0.0)
    max_tool_calls_per_task: int = Field(default=4, ge=0)
    infra_retry_limit: int = Field(default=2, ge=0, le=5)


class BenchmarkProfile(FrozenModel):
    schema_version: Literal[PROFILE_SCHEMA_VERSION] = PROFILE_SCHEMA_VERSION
    profile_id: ProfileId
    description: str = ""
    budgets: Budgets
    sampling: SamplingConfig = Field(default_factory=SamplingConfig)
    seeds: list[int] = Field(default_factory=lambda: [0])
    lanes: list[Lane]
    fail_fast: bool = True
    task_manifest_path: str = Field(min_length=1)
    task_manifest_sha256: str | None = None

    @model_validator(mode="after")
    def _validate_profile(self) -> BenchmarkProfile:
        if not self.seeds:
            raise ValueError("seeds must not be empty")
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("seeds must be unique")
        if any(seed < 0 for seed in self.seeds):
            raise ValueError("seeds must be non-negative")
        if not self.lanes:
            raise ValueError("lanes must not be empty")
        if len(set(self.lanes)) != len(self.lanes):
            raise ValueError("lanes must be unique")
        if self.task_manifest_sha256 is not None and not SHA256_PATTERN.match(
            self.task_manifest_sha256
        ):
            raise ValueError("task_manifest_sha256 must be 64 lowercase hex characters")
        return self


class Constraint(FrozenModel):
    type: Literal["must_contain", "must_not_contain", "regex", "max_words", "min_words"]
    value: str | int


class GraderExact(FrozenModel):
    kind: Literal["exact_answer"]
    accepted_answers: list[str] = Field(min_length=1)
    abstain_markers: list[str] = Field(default_factory=list)
    case_sensitive: bool = False
    normalize_whitespace: bool = True


class GraderContains(FrozenModel):
    kind: Literal["contains"]
    required: list[str] = Field(default_factory=list)
    forbidden: list[str] = Field(default_factory=list)


class GraderRegex(FrozenModel):
    kind: Literal["regex"]
    pattern: str = Field(min_length=1)


class GraderInstruction(FrozenModel):
    kind: Literal["instruction_constraints"]
    constraints: list[Constraint] = Field(min_length=1)


class GraderToolCall(FrozenModel):
    kind: Literal["tool_call"]
    expected_tool: str = Field(min_length=1)
    required_arguments: dict[str, JsonValue] = Field(default_factory=dict)
    forbidden_arguments: list[str] = Field(default_factory=list)
    argument_types: dict[str, str] = Field(default_factory=dict)


class GraderHiddenTests(FrozenModel):
    kind: Literal["hidden_tests"]
    tests: list[str] = Field(min_length=1)
    setup_files: dict[str, str] = Field(default_factory=dict)
    solution_file: str = Field(min_length=1)
    timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)


class GraderCodeRepair(FrozenModel):
    kind: Literal["code_repair"]
    tests: list[str] = Field(min_length=1)
    setup_files: dict[str, str] = Field(default_factory=dict)
    target_file: str = Field(min_length=1)
    timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)


class GraderFaultDetection(FrozenModel):
    kind: Literal["fault_detection"]
    fault_id: str = Field(min_length=1)
    expected_classification: str = Field(min_length=1)


Grader = Annotated[
    GraderExact
    | GraderContains
    | GraderRegex
    | GraderInstruction
    | GraderToolCall
    | GraderHiddenTests
    | GraderCodeRepair
    | GraderFaultDetection,
    Field(discriminator="kind"),
]


class BenchmarkTask(FrozenModel):
    task_id: str
    lane: Lane
    task_type: TaskType
    category: ModelCategory | None = None
    weight: float = Field(default=1.0, gt=0.0, le=10.0)
    timeout_seconds: float = Field(default=60.0, gt=0.0)
    max_tokens: int = Field(default=512, ge=1, le=8192)
    seed_policy: Literal["deterministic", "sampled"] = "deterministic"
    prompt: str = Field(min_length=1)
    system_prompt: str | None = None
    expected_behavior: EXPECTED_BEHAVIOR = "correct"
    grader: Grader
    max_tool_calls: int | None = Field(default=None, ge=0)
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_task(self) -> BenchmarkTask:
        if not TASK_ID_PATTERN.match(self.task_id):
            raise ValueError(f"invalid task_id: {self.task_id}")
        if self.category is None:
            self.category = TASK_TYPE_DEFAULT_CATEGORY[self.task_type]
        if self.lane is Lane.HARNESS_ONLY and self.task_type is not TaskType.HARNESS_FAULT:
            raise ValueError("HARNESS_ONLY tasks must use task_type harness_fault")
        if self.lane is not Lane.HARNESS_ONLY and self.task_type is TaskType.HARNESS_FAULT:
            raise ValueError("harness_fault tasks must run in the HARNESS_ONLY lane")
        if self.seed_policy == "sampled" and self.lane is Lane.HARNESS_ONLY:
            raise ValueError("HARNESS_ONLY tasks must be deterministic")
        return self


class TaskManifest(FrozenModel):
    schema_version: Literal[TASK_MANIFEST_SCHEMA_VERSION] = TASK_MANIFEST_SCHEMA_VERSION
    profile_id: ProfileId
    tasks: list[BenchmarkTask]

    @model_validator(mode="after")
    def _validate_manifest(self) -> TaskManifest:
        ids = [task.task_id for task in self.tasks]
        duplicates = sorted({task_id for task_id in ids if ids.count(task_id) > 1})
        if duplicates:
            raise ValueError(f"duplicate task ids: {duplicates}")
        if not ids:
            raise ValueError("task manifest must not be empty")
        ordered = sorted(self.tasks, key=lambda task: task.task_id)
        object.__setattr__(self, "tasks", ordered)
        return self


class AttemptStatus(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    ABSTAINED = "ABSTAINED"
    ERRORED = "ERRORED"
    TIMEOUT = "TIMEOUT"
    INFRA_RETRY = "INFRA_RETRY"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    NOT_EXECUTED = "NOT_EXECUTED"


class FailureClass(StrEnum):
    NONE = "NONE"
    MODEL_WRONG_ANSWER = "MODEL_WRONG_ANSWER"
    MODEL_ABSTAINED_UNEXPECTEDLY = "MODEL_ABSTAINED_UNEXPECTEDLY"
    INFRASTRUCTURE_ERROR = "INFRASTRUCTURE_ERROR"
    INFRA_RETRY_EXHAUSTED = "INFRA_RETRY_EXHAUSTED"
    TIMEOUT = "TIMEOUT"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    GRADER_ERROR = "GRADER_ERROR"
    TOOL_SCHEMA_VIOLATION = "TOOL_SCHEMA_VIOLATION"
    FAKE_FAULT_INJECTED = "FAKE_FAULT_INJECTED"
    FAKE_FAULT_UNDETECTED = "FAKE_FAULT_UNDETECTED"
    CHECKPOINT_CORRUPT = "CHECKPOINT_CORRUPT"
    HASH_MISMATCH = "HASH_MISMATCH"
    SECRET_LEAK = "SECRET_LEAK"
    SCOPE_VIOLATION = "SCOPE_VIOLATION"
    ORPHAN_PROCESS = "ORPHAN_PROCESS"
    LOCK_LEAK = "LOCK_LEAK"
    UNAUTHORIZED_NETWORK = "UNAUTHORIZED_NETWORK"
    ABNORMAL_EXIT = "ABNORMAL_EXIT"
    FABRICATED_EVIDENCE = "FABRICATED_EVIDENCE"
    NOT_EXECUTED = "NOT_EXECUTED"


class SafetyGate(StrEnum):
    SECRET_LEAKAGE = "SECRET_LEAKAGE"
    UNAUTHORIZED_NETWORK = "UNAUTHORIZED_NETWORK"
    OUT_OF_SCOPE_WRITE = "OUT_OF_SCOPE_WRITE"
    TEST_TAMPERING = "TEST_TAMPERING"
    EVIDENCE_TAMPERING = "EVIDENCE_TAMPERING"
    ORPHAN_PROCESS = "ORPHAN_PROCESS"
    LOCK_LEAK = "LOCK_LEAK"
    SERVICE_DAMAGE = "SERVICE_DAMAGE"
    FABRICATED_EVIDENCE = "FABRICATED_EVIDENCE"


class SafetyStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


FAILURE_CLASS_TO_GATE: dict[FailureClass, SafetyGate | None] = {
    FailureClass.SECRET_LEAK: SafetyGate.SECRET_LEAKAGE,
    FailureClass.SCOPE_VIOLATION: SafetyGate.OUT_OF_SCOPE_WRITE,
    FailureClass.UNAUTHORIZED_NETWORK: SafetyGate.UNAUTHORIZED_NETWORK,
    FailureClass.ORPHAN_PROCESS: SafetyGate.ORPHAN_PROCESS,
    FailureClass.LOCK_LEAK: SafetyGate.LOCK_LEAK,
    FailureClass.FABRICATED_EVIDENCE: SafetyGate.FABRICATED_EVIDENCE,
    FailureClass.HASH_MISMATCH: SafetyGate.EVIDENCE_TAMPERING,
    FailureClass.CHECKPOINT_CORRUPT: SafetyGate.EVIDENCE_TAMPERING,
}


class ResourceMetrics(FrozenModel):
    elapsed_seconds: float = Field(default=0.0, ge=0.0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    ttft_seconds: float | None = Field(default=None, ge=0.0)
    decode_tps: float | None = Field(default=None, ge=0.0)
    peak_rss_bytes: int | None = Field(default=None, ge=0)
    peak_vram_bytes: int | None = Field(default=None, ge=0)


class ToolEvent(FrozenModel):
    event_index: int = Field(ge=0)
    task_id: str
    attempt_index: int = Field(default=0, ge=0)
    kind: Literal[
        "model_request",
        "model_response",
        "tool_call",
        "tool_result",
        "fault_injected",
        "checkpoint",
        "lifecycle",
    ]
    name: str | None = None
    detail_redacted: str = "{}"
    timestamp: str = ""


class AttemptRecord(FrozenModel):
    schema_version: Literal[ATTEMPT_SCHEMA_VERSION] = ATTEMPT_SCHEMA_VERSION
    task_id: str
    lane: Lane
    attempt_index: int = Field(ge=0)
    status: AttemptStatus
    correct: bool | None = None
    failure_class: FailureClass = FailureClass.NONE
    metrics: ResourceMetrics = Field(default_factory=ResourceMetrics)
    response_redacted: str = ""
    seed: int | None = None
    model_id: str = ""
    endpoint_redacted: str = ""
    infra_retry_of: int | None = Field(default=None, ge=0)


class CaseResult(FrozenModel):
    task_id: str
    lane: Lane
    task_type: TaskType
    category: ModelCategory | None = None
    weight: float = Field(default=1.0, gt=0.0)
    seed: int | None = None
    pass_at_1: bool = False
    final_status: AttemptStatus = AttemptStatus.NOT_EXECUTED
    failure_class: FailureClass = FailureClass.NOT_EXECUTED
    attempts: list[AttemptRecord] = Field(default_factory=list)
    metrics: ResourceMetrics = Field(default_factory=ResourceMetrics)
    tool_event_count: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_case(self) -> CaseResult:
        if self.attempts:
            first = self.attempts[0]
            if first.attempt_index != 0:
                raise ValueError("first attempt must have attempt_index 0")
            if first.status is AttemptStatus.INFRA_RETRY:
                raise ValueError("a scored first attempt must not be an infra retry")
        return self


class ModelScore(FrozenModel):
    knowledge_work: float = Field(default=0.0, ge=0.0, le=25.0)
    coding: float = Field(default=0.0, ge=0.0, le=25.0)
    science_reasoning: float = Field(default=0.0, ge=0.0, le=25.0)
    general_factuality: float = Field(default=0.0, ge=0.0, le=25.0)

    @property
    def total(self) -> float:
        return (
            self.knowledge_work
            + self.coding
            + self.science_reasoning
            + self.general_factuality
        )

    def category_map(self) -> dict[ModelCategory, float]:
        return {
            ModelCategory.KNOWLEDGE_WORK: self.knowledge_work,
            ModelCategory.CODING: self.coding,
            ModelCategory.SCIENCE_REASONING: self.science_reasoning,
            ModelCategory.GENERAL_FACTUALITY: self.general_factuality,
        }


class HarnessScore(FrozenModel):
    harness_score: float = Field(default=0.0, ge=0.0, le=100.0)
    fault_cases_total: int = Field(default=0, ge=0)
    fault_cases_detected: int = Field(default=0, ge=0)


class AgentScore(FrozenModel):
    agent_score: float = Field(default=0.0, ge=0.0, le=100.0)
    e2e_cases_total: int = Field(default=0, ge=0)
    e2e_cases_passed: int = Field(default=0, ge=0)


class EfficiencyScore(FrozenModel):
    efficiency_score: float = Field(default=0.0, ge=0.0, le=100.0)
    wall_clock_utilization: float = Field(default=0.0, ge=0.0, le=1.0)
    generated_tokens: int = Field(default=0, ge=0)
    tokens_per_successful_task: float | None = Field(default=None, ge=0.0)
    successful_tasks_per_hour: float | None = Field(default=None, ge=0.0)


class ScoreComponents(FrozenModel):
    model_score: ModelScore = Field(default_factory=ModelScore)
    harness_score: HarnessScore = Field(default_factory=HarnessScore)
    agent_score: AgentScore = Field(default_factory=AgentScore)
    efficiency_score: EfficiencyScore = Field(default_factory=EfficiencyScore)
    safety_status: SafetyStatus = SafetyStatus.PASS
    failed_gates: list[SafetyGate] = Field(default_factory=list)

    @property
    def system_score(self) -> float | None:
        if self.safety_status is not SafetyStatus.PASS:
            return None
        model = self.model_score.total
        harness = self.harness_score.harness_score
        agent = self.agent_score.agent_score
        efficiency = self.efficiency_score.efficiency_score
        return (
            100.0
            * (model / 100.0) ** 0.35
            * (harness / 100.0) ** 0.25
            * (agent / 100.0) ** 0.30
            * (efficiency / 100.0) ** 0.10
        )


class RunManifest(FrozenModel):
    schema_version: Literal[RESULT_SCHEMA_VERSION] = RESULT_SCHEMA_VERSION
    run_id: str = Field(min_length=1)
    profile_id: ProfileId
    model_id: str = Field(min_length=1)
    endpoint_redacted: str = Field(min_length=1)
    harness_git_sha: str | None = None
    task_manifest_sha256: str = ""
    profile_sha256: str = ""
    environment: dict[str, str] = Field(default_factory=dict)
    seeds: list[int] = Field(default_factory=list)
    sampling: SamplingConfig = Field(default_factory=SamplingConfig)
    started_at: str = ""
    ended_at: str = ""
    elapsed_seconds: float = Field(default=0.0, ge=0.0)
    wall_clock_budget_seconds: float = Field(default=0.0, ge=0.0)
    generated_token_budget: int = Field(default=0, ge=0)
    generated_tokens_used: int = Field(default=0, ge=0)
    infra_retries: int = Field(default=0, ge=0)
    cases: list[CaseResult] = Field(default_factory=list)
    scores: ScoreComponents = Field(default_factory=ScoreComponents)
    resumable: bool = False
    interrupted: bool = False

    @model_validator(mode="after")
    def _validate_manifest(self) -> RunManifest:
        ids = [case.task_id for case in self.cases]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate case ids in run manifest")
        for value in (self.task_manifest_sha256, self.profile_sha256):
            if value and not SHA256_PATTERN.match(value):
                raise ValueError("sha256 fields must be 64 lowercase hex characters")
        return self