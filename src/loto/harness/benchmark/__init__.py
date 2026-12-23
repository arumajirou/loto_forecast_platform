"""Offline-first, reproducible LLM and agent benchmark harness.

Subsystems:

- contracts: immutable Pydantic models for profiles, tasks, attempts, events,
  metrics, scores and manifests
- manifest: strict loading and SHA-256 binding of profile/task manifests
- openai_client: OpenAI-compatible endpoint adapter (stdlib only)
- fake_model: deterministic fake model/tool adapters for harness-only lanes
- faults: deterministic harness fault scenarios
- graders: objective executable and exact graders
- scoring: independent model/harness/agent/efficiency scores plus safety gate
- reporting: atomic JSON/JSONL/JUnit/SHA256SUMS writers
- checkpoint: atomic checkpoint and resume
- execution: lane-separated runner with bounded timeouts and cleanup
- comparison: baseline vs candidate result comparison
- safety: fail-closed gate evaluation and secret detection
"""

from .checkpoint import clear_checkpoint, load_checkpoint, write_checkpoint
from .comparison import build_comparison, compare_run_dirs, load_run_manifest
from .contracts import (
    ATTEMPT_SCHEMA_VERSION,
    MODEL_CATEGORY_WEIGHTS,
    PROFILE_SCHEMA_VERSION,
    RESULT_SCHEMA_VERSION,
    TASK_MANIFEST_SCHEMA_VERSION,
    AgentScore,
    BenchmarkProfile,
    BenchmarkTask,
    CaseResult,
    EfficiencyScore,
    FailureClass,
    HarnessScore,
    Lane,
    ModelCategory,
    ModelScore,
    ProfileId,
    ResourceMetrics,
    RunManifest,
    SafetyGate,
    SafetyStatus,
    ScoreComponents,
    TaskManifest,
    TaskType,
    ToolEvent,
)
from .exceptions import (
    BenchmarkError,
    CheckpointError,
    InfrastructureError,
    ManifestError,
    ModelTimeoutError,
    SafetyViolation,
)
from .execution import BenchmarkRunner, RunOptions
from .fake_model import FakeModelAdapter, FakeReply, FakeRequest, FakeToolCall, FakeToolRegistry
from .faults import FAULT_SCENARIOS, FaultDetection, run_fault
from .graders import GradeOutcome, grade_attempt
from .hashing import sha256_file, sha256_json, sha256_text
from .manifest import load_profile, load_task_manifest, resolve_manifest_path
from .openai_client import ChatMessage, ModelReply, OpenAICompatibleAdapter, redact_endpoint
from .redaction import API_KEY_ENV_VAR, contains_secret_like, redact_json, redact_value

__all__ = [
    "ATTEMPT_SCHEMA_VERSION",
    "MODEL_CATEGORY_WEIGHTS",
    "PROFILE_SCHEMA_VERSION",
    "RESULT_SCHEMA_VERSION",
    "TASK_MANIFEST_SCHEMA_VERSION",
    "API_KEY_ENV_VAR",
    "FAULT_SCENARIOS",
    "AgentScore",
    "BenchmarkError",
    "BenchmarkProfile",
    "BenchmarkRunner",
    "BenchmarkTask",
    "CaseResult",
    "ChatMessage",
    "CheckpointError",
    "EfficiencyScore",
    "FailureClass",
    "FakeModelAdapter",
    "FakeReply",
    "FakeRequest",
    "FakeToolCall",
    "FakeToolRegistry",
    "FaultDetection",
    "GradeOutcome",
    "HarnessScore",
    "InfrastructureError",
    "Lane",
    "ManifestError",
    "ModelCategory",
    "ModelReply",
    "ModelScore",
    "ModelTimeoutError",
    "OpenAICompatibleAdapter",
    "ProfileId",
    "ResourceMetrics",
    "RunManifest",
    "RunOptions",
    "SafetyGate",
    "SafetyStatus",
    "SafetyViolation",
    "ScoreComponents",
    "TaskManifest",
    "TaskType",
    "ToolEvent",
    "build_comparison",
    "clear_checkpoint",
    "compare_run_dirs",
    "contains_secret_like",
    "grade_attempt",
    "load_checkpoint",
    "load_profile",
    "load_run_manifest",
    "load_task_manifest",
    "redact_endpoint",
    "redact_json",
    "redact_value",
    "resolve_manifest_path",
    "run_fault",
    "sha256_file",
    "sha256_json",
    "sha256_text",
    "write_checkpoint",
]
