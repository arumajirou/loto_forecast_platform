"""Deterministic baseline vs candidate run comparison.

Reads two completed run directories, reports score deltas, per-task status
flips and safety-gate changes, and writes ``comparison.json`` into the
candidate directory. A failed safety gate on either side yields ``null``
system-score deltas instead of misleading numbers.
"""

from __future__ import annotations

import json
from pathlib import Path

from .atomic_io import atomic_write_json
from .contracts import AttemptStatus, CaseResult, ModelCategory, RunManifest
from .exceptions import BenchmarkError
from .reporting import RESULT_FILENAME

COMPARISON_SCHEMA_VERSION = "loto.benchmark.comparison.v1"
COMPARISON_FILENAME = "comparison.json"
_PASS_STATUSES = {AttemptStatus.PASSED, AttemptStatus.ABSTAINED}


def load_run_manifest(run_dir: Path) -> RunManifest:
    path = run_dir / RESULT_FILENAME
    if not path.exists():
        raise BenchmarkError(f"run manifest not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BenchmarkError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise BenchmarkError(f"top-level JSON value must be an object: {path}")
    try:
        return RunManifest.model_validate(payload)
    except ValueError as exc:
        raise BenchmarkError(f"run manifest validation failed for {path}: {exc}") from exc


def _passed(case: CaseResult) -> bool:
    return case.pass_at_1 or case.final_status in _PASS_STATUSES


def _side(manifest: RunManifest) -> dict[str, object]:
    scores = manifest.scores
    return {
        "run_id": manifest.run_id,
        "profile_id": manifest.profile_id.value,
        "model_id": manifest.model_id,
        "task_manifest_sha256": manifest.task_manifest_sha256,
        "system_score": scores.system_score,
        "safety_status": scores.safety_status.value,
        "failed_gates": sorted(gate.value for gate in scores.failed_gates),
    }


def _category_deltas(baseline: RunManifest, candidate: RunManifest) -> dict[str, float]:
    base = baseline.scores.model_score.category_map()
    cand = candidate.scores.model_score.category_map()
    return {category.value: cand[category] - base[category] for category in ModelCategory}


def _task_changes(baseline: RunManifest, candidate: RunManifest) -> list[dict[str, object]]:
    base_cases = {case.task_id: case for case in baseline.cases}
    cand_cases = {case.task_id: case for case in candidate.cases}
    changes: list[dict[str, object]] = []
    for task_id in sorted(set(base_cases) | set(cand_cases)):
        base_case = base_cases.get(task_id)
        cand_case = cand_cases.get(task_id)
        if base_case is None:
            change = "added"
        elif cand_case is None:
            change = "removed"
        elif not _passed(base_case) and _passed(cand_case):
            change = "improved"
        elif _passed(base_case) and not _passed(cand_case):
            change = "regressed"
        else:
            change = "unchanged"
        changes.append(
            {
                "task_id": task_id,
                "change": change,
                "baseline_status": base_case.final_status.value if base_case else None,
                "candidate_status": cand_case.final_status.value if cand_case else None,
            }
        )
    return changes


def _delta_or_none(first: float | None, second: float | None) -> float | None:
    if first is None or second is None:
        return None
    return second - first


def build_comparison(baseline: RunManifest, candidate: RunManifest) -> dict[str, object]:
    base_scores = baseline.scores
    cand_scores = candidate.scores
    harness_delta = (
        cand_scores.harness_score.harness_score - base_scores.harness_score.harness_score
    )
    agent_delta = cand_scores.agent_score.agent_score - base_scores.agent_score.agent_score
    efficiency_delta = (
        cand_scores.efficiency_score.efficiency_score
        - base_scores.efficiency_score.efficiency_score
    )
    base_gates = set(base_scores.failed_gates)
    cand_gates = set(cand_scores.failed_gates)
    changes = _task_changes(baseline, candidate)
    return {
        "schema_version": COMPARISON_SCHEMA_VERSION,
        "baseline": _side(baseline),
        "candidate": _side(candidate),
        "deltas": {
            "system_score": _delta_or_none(base_scores.system_score, cand_scores.system_score),
            "model_total": cand_scores.model_score.total - base_scores.model_score.total,
            "harness_score": harness_delta,
            "agent_score": agent_delta,
            "efficiency_score": efficiency_delta,
            "categories": _category_deltas(baseline, candidate),
        },
        "task_changes": changes,
        "regressions": [item["task_id"] for item in changes if item["change"] == "regressed"],
        "safety_changes": {
            "baseline_gates": sorted(gate.value for gate in base_gates),
            "candidate_gates": sorted(gate.value for gate in cand_gates),
            "new_gates": sorted(gate.value for gate in cand_gates - base_gates),
            "resolved_gates": sorted(gate.value for gate in base_gates - cand_gates),
        },
    }


def write_comparison(candidate_dir: Path, comparison: dict[str, object]) -> Path:
    return atomic_write_json(candidate_dir / COMPARISON_FILENAME, comparison)


def compare_run_dirs(baseline_dir: Path, candidate_dir: Path) -> dict[str, object]:
    baseline = load_run_manifest(baseline_dir)
    candidate = load_run_manifest(candidate_dir)
    comparison = build_comparison(baseline, candidate)
    write_comparison(candidate_dir, comparison)
    return comparison
