"""Atomic artifact writers for benchmark runs.

Every artifact is written through atomic primitives so a crash never leaves a
partially written result, attempt log, event log or checksum manifest.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from .atomic_io import append_jsonl, atomic_write_json, atomic_write_text
from .contracts import (
    AttemptRecord,
    AttemptStatus,
    CaseResult,
    RunManifest,
    ScoreComponents,
    ToolEvent,
)
from .hashing import build_sha256sums

RESULT_FILENAME = "result.json"
SCORES_FILENAME = "scores.json"
ATTEMPTS_FILENAME = "attempts.jsonl"
EVENTS_FILENAME = "events.jsonl"
JUNIT_FILENAME = "junit.xml"
SUMMARY_FILENAME = "summary.md"

_PASS_STATUSES = {AttemptStatus.PASSED, AttemptStatus.ABSTAINED}
_ERROR_STATUSES = {AttemptStatus.ERRORED, AttemptStatus.TIMEOUT}
_SKIPPED_STATUSES = {AttemptStatus.NOT_EXECUTED}


def result_path(output_dir: Path) -> Path:
    return output_dir / RESULT_FILENAME


def scores_path(output_dir: Path) -> Path:
    return output_dir / SCORES_FILENAME


def attempts_path(output_dir: Path) -> Path:
    return output_dir / ATTEMPTS_FILENAME


def events_path(output_dir: Path) -> Path:
    return output_dir / EVENTS_FILENAME


def junit_path(output_dir: Path) -> Path:
    return output_dir / JUNIT_FILENAME


def summary_path(output_dir: Path) -> Path:
    return output_dir / SUMMARY_FILENAME


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_result_manifest(output_dir: Path, manifest: RunManifest) -> Path:
    return atomic_write_json(result_path(output_dir), manifest.model_dump(mode="json"))


def write_scores(output_dir: Path, scores: ScoreComponents) -> Path:
    return atomic_write_json(scores_path(output_dir), scores.model_dump(mode="json"))


def append_attempt(output_dir: Path, record: AttemptRecord) -> None:
    append_jsonl(attempts_path(output_dir), record.model_dump(mode="json"))


def append_event(output_dir: Path, event: ToolEvent) -> None:
    append_jsonl(events_path(output_dir), event.model_dump(mode="json"))


def _case_junit(case: CaseResult) -> list[str]:
    name = case.task_id
    classname = f"{case.lane.value}.{case.task_type.value}"
    time_attr = f"{case.metrics.elapsed_seconds:.3f}"
    lines = [
        f'    <testcase classname="{escape(classname)}" name="{escape(name)}" '
        f'time="{time_attr}">'
    ]
    if case.final_status in _ERROR_STATUSES:
        message = case.failure_class.value
        detail = escape(f"{case.failure_class.value}: {case.task_type.value}")
        lines.append(f'      <error message="{escape(message)}">{detail}</error>')
    elif case.final_status in _SKIPPED_STATUSES:
        lines.append('      <skipped/>')
    elif case.final_status not in _PASS_STATUSES:
        message = escape(case.failure_class.value)
        detail = escape(case.task_id)
        lines.append(f'      <failure message="{message}">{detail}</failure>')
    lines.append("    </testcase>")
    return lines


def build_junit_xml(cases: list[CaseResult]) -> str:
    tests = len(cases)
    failures = sum(
        1 for case in cases if case.final_status not in _PASS_STATUSES
        and case.final_status not in _ERROR_STATUSES
        and case.final_status not in _SKIPPED_STATUSES
    )
    errors = sum(1 for case in cases if case.final_status in _ERROR_STATUSES)
    skipped = sum(1 for case in cases if case.final_status in _SKIPPED_STATUSES)
    total_time = sum(case.metrics.elapsed_seconds for case in cases)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<testsuites>',
        f'  <testsuite name="loto-benchmark" tests="{tests}" failures="{failures}" '
        f'errors="{errors}" skipped="{skipped}" time="{total_time:.3f}">',
    ]
    for case in cases:
        lines.extend(_case_junit(case))
    lines.append("  </testsuite>")
    lines.append("</testsuites>")
    return "\n".join(lines) + "\n"


def write_junit(output_dir: Path, cases: list[CaseResult]) -> Path:
    return atomic_write_text(junit_path(output_dir), build_junit_xml(cases))


def _format_score(value: float) -> str:
    return f"{value:.2f}"


def build_summary_markdown(manifest: RunManifest) -> str:
    scores = manifest.scores
    model = scores.model_score
    harness = scores.harness_score
    agent = scores.agent_score
    efficiency = scores.efficiency_score
    system_score = scores.system_score
    system_text = _format_score(system_score) if system_score is not None else "N/A (safety gate)"
    lines = [
        "# Benchmark run summary",
        "",
        f"- run_id: {manifest.run_id}",
        f"- profile: {manifest.profile_id}",
        f"- model: {manifest.model_id}",
        f"- endpoint: {manifest.endpoint_redacted}",
        f"- started_at: {manifest.started_at}",
        f"- ended_at: {manifest.ended_at}",
        f"- elapsed_seconds: {manifest.elapsed_seconds:.1f}",
        f"- generated_tokens_used: {manifest.generated_tokens_used}",
        f"- infra_retries: {manifest.infra_retries}",
        f"- resumable: {manifest.resumable}",
        f"- interrupted: {manifest.interrupted}",
        "",
        "## Scores",
        "",
        f"- model_total (of 100): {_format_score(model.total)}",
    ]
    for category, points in model.category_map().items():
        lines.append(f"  - {category.value}: {_format_score(points)}")
    lines.extend(
        [
            f"- harness (fault detection): {_format_score(harness.harness_score)} "
            f"({harness.fault_cases_detected}/{harness.fault_cases_total})",
            f"- agent (end-to-end): {_format_score(agent.agent_score)} "
            f"({agent.e2e_cases_passed}/{agent.e2e_cases_total})",
            f"- efficiency: {_format_score(efficiency.efficiency_score)} "
            f"(wall utilization {efficiency.wall_clock_utilization:.2f})",
            f"- system score: {system_text}",
            "",
            "## Safety",
            "",
            f"- status: {scores.safety_status.value}",
        ]
    )
    if scores.failed_gates:
        for gate in scores.failed_gates:
            lines.append(f"- failed gate: {gate.value}")
    else:
        lines.append("- failed gates: none")
    lines.append("")
    return "\n".join(lines)


def write_summary(output_dir: Path, manifest: RunManifest) -> Path:
    return atomic_write_text(summary_path(output_dir), build_summary_markdown(manifest))


def write_checksums(output_dir: Path) -> Path:
    artifacts = [
        result_path(output_dir),
        scores_path(output_dir),
        attempts_path(output_dir),
        events_path(output_dir),
        junit_path(output_dir),
        summary_path(output_dir),
    ]
    content = build_sha256sums(output_dir, artifacts)
    target = output_dir / "SHA256SUMS"
    return atomic_write_text(target, content)