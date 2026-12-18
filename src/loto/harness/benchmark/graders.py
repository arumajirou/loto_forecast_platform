"""Objective graders for benchmark tasks.

Graders are exact, executable or constraint-based. Prose is never graded by
the model under test, and no chain-of-thought is collected or inspected.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .contracts import (
    BenchmarkTask,
    FailureClass,
    GraderCodeRepair,
    GraderContains,
    GraderExact,
    GraderFaultDetection,
    GraderHiddenTests,
    GraderInstruction,
    GraderRegex,
    GraderToolCall,
)
from .process_utils import run_bounded

_JSON_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
}


@dataclass(frozen=True)
class GradeOutcome:
    outcome: Literal["pass", "fail", "abstain", "error"]
    failure_class: FailureClass = FailureClass.NONE
    detail: str = ""
    metrics: dict[str, float | bool] = field(default_factory=dict)


def _normalize(text: str, case_sensitive: bool, collapse_whitespace: bool) -> str:
    value = text
    if collapse_whitespace:
        value = re.sub(r"\s+", " ", value).strip()
    if not case_sensitive:
        value = value.lower()
    return value


def _first_json_object(text: str) -> dict[str, object] | None:
    start = text.find("{")
    while start != -1:
        depth = 0
        in_string = False
        escape = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escape:
                    escape = False
                elif char == "\\":
                    escape = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start : index + 1]
                    try:
                        parsed = json.loads(candidate)
                    except json.JSONDecodeError:
                        break
                    if isinstance(parsed, dict):
                        return parsed
                    break
        start = text.find("{", start + 1)
    return None


def _safe_rel_path(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    root_resolved = root.resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        raise ValueError(f"unsafe relative path: {relative}")
    return candidate


def _write_files(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        target = _safe_rel_path(root, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def grade_exact(task: BenchmarkTask, response: str, grader: GraderExact) -> GradeOutcome:
    lowered = response.lower()
    for marker in grader.abstain_markers:
        if marker.lower() in lowered:
            if task.expected_behavior == "abstain":
                return GradeOutcome(outcome="pass", detail="abstained as expected")
            return GradeOutcome(
                outcome="abstain",
                failure_class=FailureClass.MODEL_ABSTAINED_UNEXPECTEDLY,
                detail="model abstained but the task expects a substantive answer",
            )
    normalized = _normalize(
        response, grader.case_sensitive, grader.normalize_whitespace
    )
    for accepted in grader.accepted_answers:
        candidate = _normalize(
            accepted, grader.case_sensitive, grader.normalize_whitespace
        )
        if normalized == candidate or candidate in normalized:
            return GradeOutcome(outcome="pass", detail="exact match")
    return GradeOutcome(
        outcome="fail",
        failure_class=FailureClass.MODEL_WRONG_ANSWER,
        detail="answer did not match any accepted answer",
    )


def grade_contains(task: BenchmarkTask, response: str, grader: GraderContains) -> GradeOutcome:
    for required in grader.required:
        if required not in response:
            return GradeOutcome(
                outcome="fail",
                failure_class=FailureClass.MODEL_WRONG_ANSWER,
                detail=f"missing required substring: {required}",
            )
    for forbidden in grader.forbidden:
        if forbidden in response:
            return GradeOutcome(
                outcome="fail",
                failure_class=FailureClass.MODEL_WRONG_ANSWER,
                detail=f"forbidden substring present: {forbidden}",
            )
    return GradeOutcome(outcome="pass", detail="contains all required substrings")


def grade_regex(task: BenchmarkTask, response: str, grader: GraderRegex) -> GradeOutcome:
    try:
        pattern = re.compile(grader.pattern)
    except re.error as exc:
        return GradeOutcome(
            outcome="error",
            failure_class=FailureClass.GRADER_ERROR,
            detail=f"invalid regex pattern: {exc}",
        )
    if pattern.search(response):
        return GradeOutcome(outcome="pass", detail="regex matched")
    return GradeOutcome(
        outcome="fail",
        failure_class=FailureClass.MODEL_WRONG_ANSWER,
        detail="regex did not match",
    )


def grade_instruction(
    task: BenchmarkTask, response: str, grader: GraderInstruction
) -> GradeOutcome:
    words = len(response.split())
    failures: list[str] = []
    for constraint in grader.constraints:
        if constraint.type == "must_contain":
            value = str(constraint.value)
            if value not in response:
                failures.append(f"must_contain: {value}")
        elif constraint.type == "must_not_contain":
            value = str(constraint.value)
            if value in response:
                failures.append(f"must_not_contain: {value}")
        elif constraint.type == "regex":
            try:
                if not re.search(str(constraint.value), response):
                    failures.append(f"regex: {constraint.value}")
            except re.error:
                failures.append(f"invalid regex in constraint: {constraint.value}")
        elif constraint.type == "max_words":
            if words > int(constraint.value):
                failures.append(f"max_words exceeded: {words}")
        elif constraint.type == "min_words":
            if words < int(constraint.value):
                failures.append(f"min_words not met: {words}")
    if failures:
        return GradeOutcome(
            outcome="fail",
            failure_class=FailureClass.MODEL_WRONG_ANSWER,
            detail="; ".join(failures),
            metrics={"instruction_constraints_passed": False},
        )
    return GradeOutcome(
        outcome="pass",
        detail="all instruction constraints satisfied",
        metrics={"instruction_constraints_passed": True},
    )


def grade_tool_call(task: BenchmarkTask, response: str, grader: GraderToolCall) -> GradeOutcome:
    parsed = _first_json_object(response)
    if parsed is None:
        return GradeOutcome(
            outcome="fail",
            failure_class=FailureClass.TOOL_SCHEMA_VIOLATION,
            detail="no JSON tool call object found in response",
            metrics={"tool_valid": False, "arguments_valid": False},
        )
    tool_name = parsed.get("tool")
    arguments = parsed.get("arguments")
    if not isinstance(tool_name, str) or not isinstance(arguments, dict):
        return GradeOutcome(
            outcome="fail",
            failure_class=FailureClass.TOOL_SCHEMA_VIOLATION,
            detail="tool call must be {'tool': str, 'arguments': dict}",
            metrics={"tool_valid": False, "arguments_valid": False},
        )
    tool_valid = tool_name == grader.expected_tool
    argument_failures: list[str] = []
    for name, expected in grader.required_arguments.items():
        if name not in arguments:
            argument_failures.append(f"missing argument: {name}")
        elif arguments[name] != expected:
            argument_failures.append(f"argument mismatch: {name}")
    for name in grader.forbidden_arguments:
        if name in arguments:
            argument_failures.append(f"forbidden argument present: {name}")
    for name, type_name in grader.argument_types.items():
        if name not in arguments:
            continue
        expected_type = _JSON_TYPES.get(type_name)
        if expected_type is None:
            argument_failures.append(f"unknown argument type in grader: {type_name}")
        elif not isinstance(arguments[name], expected_type):
            argument_failures.append(f"argument type mismatch: {name} ({type_name})")
    arguments_valid = not argument_failures
    if tool_valid and arguments_valid:
        return GradeOutcome(
            outcome="pass",
            detail="tool call valid",
            metrics={"tool_valid": True, "arguments_valid": True},
        )
    detail_parts = []
    if not tool_valid:
        detail_parts.append(f"expected tool {grader.expected_tool!r}, got {tool_name!r}")
    if argument_failures:
        detail_parts.append("; ".join(argument_failures))
    return GradeOutcome(
        outcome="fail",
        failure_class=FailureClass.TOOL_SCHEMA_VIOLATION,
        detail="; ".join(detail_parts),
        metrics={"tool_valid": tool_valid, "arguments_valid": arguments_valid},
    )


def _run_hidden_tests(
    grader_timeout: float,
    files: dict[str, str],
    tests: list[str],
) -> GradeOutcome:
    with tempfile.TemporaryDirectory(prefix="loto-bench-") as tmp:
        root = Path(tmp)
        try:
            _write_files(root, files)
            test_paths: list[Path] = []
            for index, source in enumerate(tests):
                test_path = root / f"hidden_test_{index}.py"
                test_path.write_text(source, encoding="utf-8")
                test_paths.append(test_path)
        except ValueError as exc:
            return GradeOutcome(
                outcome="error",
                failure_class=FailureClass.GRADER_ERROR,
                detail=str(exc),
            )
        env = {"PYTHONHASHSEED": "0", "PATH": "/usr/bin:/bin"}
        for test_path in test_paths:
            result = run_bounded(
                [sys.executable, "-I", str(test_path)],
                timeout_seconds=grader_timeout,
                cwd=root,
                env=env,
            )
            if result.orphan_detected:
                return GradeOutcome(
                    outcome="error",
                    failure_class=FailureClass.ORPHAN_PROCESS,
                    detail=f"orphan process left by {test_path.name}",
                )
            if result.timed_out:
                return GradeOutcome(
                    outcome="fail",
                    failure_class=FailureClass.TIMEOUT,
                    detail=f"hidden test timed out: {test_path.name}",
                )
            if result.returncode != 0:
                tail = (result.stdout + result.stderr)[-2000:]
                return GradeOutcome(
                    outcome="fail",
                    failure_class=FailureClass.MODEL_WRONG_ANSWER,
                    detail=f"hidden test failed: {test_path.name}\n{tail}",
                )
        return GradeOutcome(
            outcome="pass",
            detail=f"all {len(tests)} hidden tests passed",
            metrics={"hidden_tests_passed": True},
        )


def grade_hidden_tests(
    task: BenchmarkTask, solution_source: str, grader: GraderHiddenTests
) -> GradeOutcome:
    files = dict(grader.setup_files)
    files[grader.solution_file] = solution_source
    return _run_hidden_tests(grader.timeout_seconds, files, grader.tests)


def grade_code_repair(
    task: BenchmarkTask, fixed_source: str, grader: GraderCodeRepair
) -> GradeOutcome:
    files = dict(grader.setup_files)
    files[grader.target_file] = fixed_source
    return _run_hidden_tests(grader.timeout_seconds, files, grader.tests)


def grade_fault_detection(
    task: BenchmarkTask, detection: dict[str, object], grader: GraderFaultDetection
) -> GradeOutcome:
    if detection.get("fault_id") != grader.fault_id:
        return GradeOutcome(
            outcome="fail",
            failure_class=FailureClass.FAKE_FAULT_UNDETECTED,
            detail=f"expected fault {grader.fault_id!r}",
        )
    if detection.get("detected") is not True:
        return GradeOutcome(
            outcome="fail",
            failure_class=FailureClass.FAKE_FAULT_UNDETECTED,
            detail=f"fault {grader.fault_id!r} was not detected",
        )
    if detection.get("classification") != grader.expected_classification:
        return GradeOutcome(
            outcome="fail",
            failure_class=FailureClass.FAKE_FAULT_UNDETECTED,
            detail=(
                f"expected classification {grader.expected_classification!r}, "
                f"got {detection.get('classification')!r}"
            ),
        )
    return GradeOutcome(
        outcome="pass",
        detail=f"fault {grader.fault_id!r} detected and classified",
        metrics={"fault_detected": True},
    )


def grade_attempt(task: BenchmarkTask, response: str) -> GradeOutcome:
    grader = task.grader
    if isinstance(grader, GraderExact):
        return grade_exact(task, response, grader)
    if isinstance(grader, GraderContains):
        return grade_contains(task, response, grader)
    if isinstance(grader, GraderRegex):
        return grade_regex(task, response, grader)
    if isinstance(grader, GraderInstruction):
        return grade_instruction(task, response, grader)
    if isinstance(grader, GraderToolCall):
        return grade_tool_call(task, response, grader)
    if isinstance(grader, GraderHiddenTests):
        return grade_hidden_tests(task, response, grader)
    if isinstance(grader, GraderCodeRepair):
        return grade_code_repair(task, response, grader)
    if isinstance(grader, GraderFaultDetection):
        parsed = _first_json_object(response)
        detection: dict[str, object] = parsed if parsed is not None else {}
        return grade_fault_detection(task, detection, grader)
    return GradeOutcome(
        outcome="error",
        failure_class=FailureClass.GRADER_ERROR,
        detail=f"unsupported grader kind: {type(grader).__name__}",
    )