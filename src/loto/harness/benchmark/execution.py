"""Lane-separated benchmark runner.

The runner executes a hash-bound task manifest lane by lane with bounded
timeouts, infra retries, budget enforcement, atomic checkpoints and cleanup.
It fails closed on safety violations and never touches non-loopback endpoints.
"""

from __future__ import annotations

import fcntl
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Literal

from .checkpoint import clear_checkpoint, load_checkpoint, write_checkpoint
from .contracts import (
    AttemptRecord,
    AttemptStatus,
    BenchmarkProfile,
    BenchmarkTask,
    CaseResult,
    FailureClass,
    GraderFaultDetection,
    Lane,
    ProfileId,
    ResourceMetrics,
    RunManifest,
    SamplingConfig,
    TaskManifest,
    ToolEvent,
)
from .exceptions import BenchmarkError, CheckpointError, InfrastructureError, ModelTimeoutError
from .fake_model import FakeToolCall, FakeToolRegistry
from .faults import run_fault
from .graders import GradeOutcome, _first_json_object, grade_attempt
from .hashing import sha256_text
from .manifest import load_profile, load_task_manifest, resolve_manifest_path
from .openai_client import ChatMessage, OpenAICompatibleAdapter, redact_endpoint
from .redaction import redact_json
from .reporting import (
    append_attempt,
    append_event,
    utc_now_iso,
    write_checksums,
    write_junit,
    write_result_manifest,
    write_scores,
    write_summary,
)
from .safety import assert_loopback_url, enforce_clean_artifacts
from .scoring import collect_failed_gates, compute_scores

_LOCK_FILENAME = "benchmark.lock"
_PASS_STATUSES = {AttemptStatus.PASSED, AttemptStatus.ABSTAINED}
_EventKind = Literal[
    "model_request",
    "model_response",
    "tool_call",
    "tool_result",
    "fault_injected",
    "checkpoint",
    "lifecycle",
]


@dataclass(frozen=True)
class RunOptions:
    profile_path: Path
    base_url: str
    model_id: str
    output_dir: Path
    resume: bool = False
    search_root: Path | None = None
    adapter: OpenAICompatibleAdapter | None = None


@dataclass
class _TaskRunResult:
    case: CaseResult
    events: list[ToolEvent] = field(default_factory=list)


@dataclass
class _ChatResult:
    content: str
    events: list[ToolEvent]
    prompt_tokens: int
    completion_tokens: int
    tool_calls: int
    ttft_seconds: float | None
    decode_seconds: float | None


def _messages_for(task: BenchmarkTask) -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    if task.system_prompt:
        messages.append(ChatMessage(role="system", content=task.system_prompt))
    messages.append(ChatMessage(role="user", content=task.prompt))
    return messages


def _detail(value: object) -> str:
    return redact_json(value)


def _status_from_outcome(
    outcome: GradeOutcome, expected_behavior: str
) -> tuple[AttemptStatus, FailureClass]:
    if outcome.outcome == "pass":
        return AttemptStatus.PASSED, FailureClass.NONE
    if outcome.outcome == "abstain":
        if expected_behavior == "abstain":
            return AttemptStatus.ABSTAINED, FailureClass.NONE
        return AttemptStatus.FAILED, FailureClass.MODEL_ABSTAINED_UNEXPECTEDLY
    if outcome.outcome == "error":
        failure = outcome.failure_class
        if failure is FailureClass.NONE:
            failure = FailureClass.GRADER_ERROR
        return AttemptStatus.ERRORED, failure
    failure = outcome.failure_class
    if failure is FailureClass.NONE:
        failure = FailureClass.MODEL_WRONG_ANSWER
    return AttemptStatus.FAILED, failure


class BenchmarkRunner:
    def __init__(self, options: RunOptions) -> None:
        self.options = options
        self._lock_file: IO[str] | None = None
        self._event_index = 0
        self._infra_retries = 0
        self._generated_tokens = 0

    def run(self) -> RunManifest:
        options = self.options
        assert_loopback_url(options.base_url)
        profile, profile_sha = load_profile(options.profile_path)
        search_root = options.search_root or Path.cwd()
        manifest_path = resolve_manifest_path(profile, search_root)
        manifest, manifest_sha = load_task_manifest(
            manifest_path,
            profile_id=profile.profile_id,
            expected_sha256=profile.task_manifest_sha256,
        )
        output_dir = options.output_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        run_id = self._derive_run_id(profile, manifest_sha)
        self._acquire_lock(output_dir)
        try:
            return self._execute(profile, manifest, profile_sha, manifest_sha, run_id, output_dir)
        finally:
            self._release_lock()

    def _derive_run_id(self, profile: BenchmarkProfile, manifest_sha: str) -> str:
        seed_material = "|".join(
            (
                profile.profile_id.value,
                self.options.model_id,
                redact_endpoint(self.options.base_url),
                manifest_sha,
            )
        )
        return f"run-{sha256_text(seed_material)[:16]}"

    def _acquire_lock(self, output_dir: Path) -> None:
        lock_path = output_dir / _LOCK_FILENAME
        handle = lock_path.open("w", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            raise BenchmarkError(
                f"benchmark lock is held by another run: {lock_path}"
            ) from None
        self._lock_file = handle

    def _release_lock(self) -> None:
        if self._lock_file is None:
            return
        try:
            fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_UN)
        finally:
            self._lock_file.close()
            self._lock_file = None

    def _execute(
        self,
        profile: BenchmarkProfile,
        manifest: TaskManifest,
        profile_sha: str,
        manifest_sha: str,
        run_id: str,
        output_dir: Path,
    ) -> RunManifest:
        budgets = profile.budgets
        started = time.monotonic()
        started_at = utc_now_iso()
        completed: dict[str, CaseResult] = {}
        if self.options.resume:
            completed = self._load_resume_state(output_dir, run_id)
        adapter = self.options.adapter or OpenAICompatibleAdapter(
            self.options.base_url,
            self.options.model_id,
            timeout_seconds=budgets.per_task_timeout_seconds,
        )
        registry = self._default_registry()
        interrupted = False
        for task in manifest.tasks:
            if task.task_id in completed:
                continue
            if interrupted:
                completed[task.task_id] = self._not_executed(task)
                continue
            elapsed = time.monotonic() - started
            if elapsed > budgets.wall_clock_seconds:
                interrupted = True
                completed[task.task_id] = self._budget_case(task, "wall clock budget")
                continue
            if self._generated_tokens + task.max_tokens > budgets.generated_token_limit:
                interrupted = True
                completed[task.task_id] = self._budget_case(task, "token budget")
                continue
            result = self._run_task(task, profile, adapter, registry)
            for record in result.case.attempts:
                append_attempt(output_dir, record)
            for event in result.events:
                append_event(output_dir, event)
            completed[task.task_id] = result.case
            self._write_checkpoint(output_dir, run_id, completed)
            if profile.fail_fast and collect_failed_gates(list(completed.values())):
                interrupted = True
        ordered = [completed[task.task_id] for task in manifest.tasks]
        elapsed = time.monotonic() - started
        scores = compute_scores(
            ordered,
            elapsed_seconds=elapsed,
            wall_clock_budget_seconds=budgets.wall_clock_seconds,
            generated_token_budget=budgets.generated_token_limit,
        )
        manifest_out = RunManifest(
            run_id=run_id,
            profile_id=profile.profile_id,
            model_id=self.options.model_id,
            endpoint_redacted=redact_endpoint(self.options.base_url),
            task_manifest_sha256=manifest_sha,
            profile_sha256=profile_sha,
            environment={
                "python": sys.version.split()[0],
                "platform": sys.platform,
            },
            seeds=list(profile.seeds),
            sampling=profile.sampling,
            started_at=started_at,
            ended_at=utc_now_iso(),
            elapsed_seconds=elapsed,
            wall_clock_budget_seconds=budgets.wall_clock_seconds,
            generated_token_budget=budgets.generated_token_limit,
            generated_tokens_used=self._generated_tokens,
            infra_retries=self._infra_retries,
            cases=ordered,
            scores=scores,
            resumable=profile.profile_id == ProfileId.NIGHTLY,
            interrupted=interrupted,
        )
        write_result_manifest(output_dir, manifest_out)
        write_scores(output_dir, scores)
        write_junit(output_dir, ordered)
        write_summary(output_dir, manifest_out)
        enforce_clean_artifacts(output_dir)
        write_checksums(output_dir)
        clear_checkpoint(output_dir)
        return manifest_out

    def _default_registry(self) -> FakeToolRegistry:
        registry = FakeToolRegistry()
        registry.register("echo", lambda arguments: {"echo": arguments})
        registry.register(
            "calculator",
            lambda arguments: {"result": float(arguments.get("value", 0))},
        )
        return registry

    def _not_executed(self, task: BenchmarkTask) -> CaseResult:
        return CaseResult(
            task_id=task.task_id,
            lane=task.lane,
            task_type=task.task_type,
            category=task.category,
            weight=task.weight,
            final_status=AttemptStatus.NOT_EXECUTED,
            failure_class=FailureClass.NOT_EXECUTED,
        )

    def _budget_case(self, task: BenchmarkTask, reason: str) -> CaseResult:
        record = AttemptRecord(
            task_id=task.task_id,
            lane=task.lane,
            attempt_index=0,
            status=AttemptStatus.BUDGET_EXCEEDED,
            failure_class=FailureClass.BUDGET_EXCEEDED,
            response_redacted=reason,
        )
        return CaseResult(
            task_id=task.task_id,
            lane=task.lane,
            task_type=task.task_type,
            category=task.category,
            weight=task.weight,
            final_status=AttemptStatus.BUDGET_EXCEEDED,
            failure_class=FailureClass.BUDGET_EXCEEDED,
            attempts=[record],
        )

    def _load_resume_state(self, output_dir: Path, run_id: str) -> dict[str, CaseResult]:
        try:
            state = load_checkpoint(output_dir, run_id)
        except CheckpointError:
            return {}
        raw_tokens = state.get("generated_tokens")
        if isinstance(raw_tokens, (int, float)) and raw_tokens >= 0:
            self._generated_tokens = int(raw_tokens)
        raw_cases = state.get("completed")
        if not isinstance(raw_cases, list):
            return {}
        restored: dict[str, CaseResult] = {}
        for entry in raw_cases:
            if not isinstance(entry, dict) or not isinstance(entry.get("task_id"), str):
                continue
            try:
                case = CaseResult.model_validate(entry)
            except ValueError:
                continue
            restored[case.task_id] = case
        return restored

    def _write_checkpoint(
        self, output_dir: Path, run_id: str, completed: dict[str, CaseResult]
    ) -> None:
        state: dict[str, object] = {
            "completed": [case.model_dump(mode="json") for case in completed.values()],
            "generated_tokens": self._generated_tokens,
        }
        write_checkpoint(output_dir, run_id, state)

    def _emit(
        self,
        task_id: str,
        kind: _EventKind,
        *,
        name: str | None = None,
        detail_redacted: str = "{}",
    ) -> ToolEvent:
        event = ToolEvent(
            event_index=self._event_index,
            task_id=task_id,
            kind=kind,
            name=name,
            detail_redacted=detail_redacted,
            timestamp=utc_now_iso(),
        )
        self._event_index += 1
        return event

    def _run_task(
        self,
        task: BenchmarkTask,
        profile: BenchmarkProfile,
        adapter: OpenAICompatibleAdapter,
        registry: FakeToolRegistry,
    ) -> _TaskRunResult:
        if task.lane is Lane.HARNESS_ONLY:
            return self._run_harness_task(task)
        return self._run_model_task(task, profile, adapter, registry)

    def _run_harness_task(self, task: BenchmarkTask) -> _TaskRunResult:
        grader = task.grader
        if not isinstance(grader, GraderFaultDetection):
            raise BenchmarkError(
                f"harness task {task.task_id!r} requires a fault_detection grader"
            )
        started = time.monotonic()
        try:
            detection = run_fault(grader.fault_id)
        except KeyError:
            raise BenchmarkError(
                f"unknown fault id in task manifest: {grader.fault_id!r}"
            ) from None
        payload = json.dumps(
            {
                "fault_id": detection.fault_id,
                "detected": detection.detected,
                "classification": detection.classification,
                "detail": detection.detail,
            }
        )
        outcome = grade_attempt(task, payload)
        elapsed = time.monotonic() - started
        events = [
            self._emit(
                task.task_id,
                "fault_injected",
                name=grader.fault_id,
                detail_redacted=_detail({"classification": detection.classification}),
            )
        ]
        status, failure_class = _status_from_outcome(outcome, task.expected_behavior)
        record = AttemptRecord(
            task_id=task.task_id,
            lane=task.lane,
            attempt_index=0,
            status=status,
            correct=status is AttemptStatus.PASSED,
            failure_class=failure_class,
            metrics=ResourceMetrics(elapsed_seconds=elapsed),
            response_redacted=redact_json(payload),
        )
        case = CaseResult(
            task_id=task.task_id,
            lane=task.lane,
            task_type=task.task_type,
            category=task.category,
            weight=task.weight,
            pass_at_1=status is AttemptStatus.PASSED,
            final_status=status,
            failure_class=failure_class,
            attempts=[record],
            metrics=ResourceMetrics(elapsed_seconds=elapsed),
            tool_event_count=len(events),
        )
        return _TaskRunResult(case=case, events=events)

    def _run_model_task(
        self,
        task: BenchmarkTask,
        profile: BenchmarkProfile,
        adapter: OpenAICompatibleAdapter,
        registry: FakeToolRegistry,
    ) -> _TaskRunResult:
        budgets = profile.budgets
        sampling = profile.sampling
        max_tool_calls = (
            task.max_tool_calls
            if task.max_tool_calls is not None
            else budgets.max_tool_calls_per_task
        )
        seeds: list[int | None] = (
            list(profile.seeds) if task.seed_policy == "sampled" else [None]
        )
        attempts: list[AttemptRecord] = []
        events: list[ToolEvent] = []
        generated = 0
        elapsed_total = 0.0
        seed_outcomes: list[tuple[AttemptStatus, FailureClass]] = []
        attempt_index = 0
        for seed in seeds:
            retries = 0
            seed_status = AttemptStatus.FAILED
            seed_failure = FailureClass.MODEL_WRONG_ANSWER
            while True:
                call_started = time.monotonic()
                try:
                    chat = self._chat_with_tools(
                        task, adapter, registry, sampling, seed, max_tool_calls
                    )
                except ModelTimeoutError:
                    elapsed = time.monotonic() - call_started
                    elapsed_total += elapsed
                    seed_status = AttemptStatus.TIMEOUT
                    seed_failure = FailureClass.TIMEOUT
                    attempts.append(
                        self._record(
                            task,
                            attempt_index,
                            AttemptStatus.TIMEOUT,
                            FailureClass.TIMEOUT,
                            seed,
                            elapsed,
                        )
                    )
                    break
                except InfrastructureError as exc:
                    elapsed = time.monotonic() - call_started
                    elapsed_total += elapsed
                    if retries >= budgets.infra_retry_limit:
                        seed_status = AttemptStatus.ERRORED
                        seed_failure = FailureClass.INFRA_RETRY_EXHAUSTED
                        retry_of = attempt_index - 1 if attempt_index > 0 else None
                        attempts.append(
                            self._record(
                                task,
                                attempt_index,
                                AttemptStatus.ERRORED,
                                FailureClass.INFRA_RETRY_EXHAUSTED,
                                seed,
                                elapsed,
                                detail=str(exc),
                                infra_retry_of=retry_of,
                            )
                        )
                        break
                    retries += 1
                    self._infra_retries += 1
                    first_failure = not attempts
                    record_status = (
                        AttemptStatus.ERRORED if first_failure else AttemptStatus.INFRA_RETRY
                    )
                    retry_of = attempt_index - 1 if attempt_index > 0 else None
                    attempts.append(
                        self._record(
                            task,
                            attempt_index,
                            record_status,
                            FailureClass.INFRASTRUCTURE_ERROR,
                            seed,
                            elapsed,
                            detail=str(exc),
                            infra_retry_of=retry_of,
                        )
                    )
                    attempt_index += 1
                    continue
                elapsed = time.monotonic() - call_started
                elapsed_total += elapsed
                generated += chat.completion_tokens
                events.extend(chat.events)
                outcome = grade_attempt(task, chat.content)
                status, seed_failure = _status_from_outcome(
                    outcome, task.expected_behavior
                )
                seed_status = status
                decode_tps = (
                    chat.completion_tokens / chat.decode_seconds
                    if chat.decode_seconds and chat.decode_seconds > 0
                    else None
                )
                record = self._record(
                    task,
                    attempt_index,
                    status,
                    seed_failure,
                    seed,
                    elapsed,
                    detail=chat.content,
                    infra_retry_of=attempt_index - 1 if attempt_index > 0 else None,
                )
                record.metrics = ResourceMetrics(
                    elapsed_seconds=elapsed,
                    prompt_tokens=chat.prompt_tokens,
                    completion_tokens=chat.completion_tokens,
                    tool_calls=chat.tool_calls,
                    ttft_seconds=chat.ttft_seconds,
                    decode_tps=decode_tps,
                )
                attempts.append(record)
                break
            seed_outcomes.append((seed_status, seed_failure))
        self._generated_tokens += generated
        all_passed = bool(seed_outcomes) and all(
            status in _PASS_STATUSES for status, _ in seed_outcomes
        )
        if all_passed:
            final_status = AttemptStatus.PASSED
            failure_class = FailureClass.NONE
        else:
            errors = [
                (status, failure)
                for status, failure in seed_outcomes
                if status in {AttemptStatus.ERRORED, AttemptStatus.TIMEOUT}
            ]
            if errors:
                final_status, failure_class = errors[-1]
            else:
                final_status = AttemptStatus.FAILED
                failure_class = FailureClass.MODEL_WRONG_ANSWER
        case = CaseResult(
            task_id=task.task_id,
            lane=task.lane,
            task_type=task.task_type,
            category=task.category,
            weight=task.weight,
            seed=seeds[0] if len(seeds) == 1 else None,
            pass_at_1=all_passed,
            final_status=final_status,
            failure_class=failure_class,
            attempts=attempts,
            metrics=ResourceMetrics(
                elapsed_seconds=elapsed_total,
                completion_tokens=generated,
            ),
            tool_event_count=len(events),
        )
        return _TaskRunResult(case=case, events=events)

    def _record(
        self,
        task: BenchmarkTask,
        attempt_index: int,
        status: AttemptStatus,
        failure_class: FailureClass,
        seed: int | None,
        elapsed: float,
        *,
        detail: str = "",
        infra_retry_of: int | None = None,
    ) -> AttemptRecord:
        return AttemptRecord(
            task_id=task.task_id,
            lane=task.lane,
            attempt_index=attempt_index,
            status=status,
            correct=status in _PASS_STATUSES,
            failure_class=failure_class,
            metrics=ResourceMetrics(elapsed_seconds=elapsed),
            response_redacted=redact_json(detail)[:2000],
            seed=seed,
            model_id=self.options.model_id,
            endpoint_redacted=redact_endpoint(self.options.base_url),
            infra_retry_of=infra_retry_of,
        )

    def _chat_with_tools(
        self,
        task: BenchmarkTask,
        adapter: OpenAICompatibleAdapter,
        registry: FakeToolRegistry,
        sampling: SamplingConfig,
        seed: int | None,
        max_tool_calls: int,
    ) -> _ChatResult:
        events: list[ToolEvent] = []
        messages = _messages_for(task)
        events.append(
            self._emit(
                task.task_id,
                "model_request",
                name=self.options.model_id,
                detail_redacted=_detail({"max_tokens": task.max_tokens}),
            )
        )
        reply = adapter.chat(
            messages,
            max_tokens=task.max_tokens,
            temperature=sampling.temperature,
            top_p=sampling.top_p,
            seed=seed,
            stop=sampling.stop,
        )
        events.append(
            self._emit(
                task.task_id,
                "model_response",
                name=self.options.model_id,
                detail_redacted=_detail({"finish_reason": reply.finish_reason}),
            )
        )
        completion_tokens = reply.completion_tokens
        prompt_tokens = reply.prompt_tokens
        tool_calls = 0
        ttft = reply.ttft_seconds
        decode_seconds = reply.decode_seconds
        content = reply.content
        for _ in range(max_tool_calls):
            parsed = _first_json_object(content)
            if parsed is None or "tool" not in parsed:
                break
            tool_name = str(parsed.get("tool", ""))
            raw_arguments = parsed.get("arguments")
            if isinstance(raw_arguments, dict):
                arguments: dict[str, object] = dict(raw_arguments)
            else:
                arguments = {
                    key: value for key, value in parsed.items() if key != "tool"
                }
            call = FakeToolCall(name=tool_name, arguments=arguments)
            events.append(
                self._emit(
                    task.task_id,
                    "tool_call",
                    name=tool_name,
                    detail_redacted=_detail(arguments),
                )
            )
            result = registry.call(call)
            tool_calls += 1
            events.append(
                self._emit(
                    task.task_id,
                    "tool_result",
                    name=tool_name,
                    detail_redacted=_detail(result),
                )
            )
            messages.append(ChatMessage(role="assistant", content=content))
            messages.append(
                ChatMessage(role="user", content=json.dumps({"tool_result": result}))
            )
            events.append(
                self._emit(
                    task.task_id,
                    "model_request",
                    name=self.options.model_id,
                    detail_redacted=_detail({"max_tokens": task.max_tokens}),
                )
            )
            follow_up = adapter.chat(
                messages,
                max_tokens=task.max_tokens,
                temperature=sampling.temperature,
                top_p=sampling.top_p,
                seed=seed,
                stop=sampling.stop,
            )
            completion_tokens += follow_up.completion_tokens
            prompt_tokens = max(prompt_tokens, follow_up.prompt_tokens)
            content = follow_up.content
            events.append(
                self._emit(
                    task.task_id,
                    "model_response",
                    name=self.options.model_id,
                    detail_redacted=_detail({"finish_reason": follow_up.finish_reason}),
                )
            )
        return _ChatResult(
            content=content,
            events=events,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            tool_calls=tool_calls,
            ttft_seconds=ttft,
            decode_seconds=decode_seconds,
        )