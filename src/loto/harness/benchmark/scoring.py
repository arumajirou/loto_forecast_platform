"""Score computation for benchmark runs.

Model score is four categories scaled to 25 points each. Harness score comes
from fault-detection cases, agent score from end-to-end cases, efficiency from
budget utilization. Safety gates are fail-closed and never contribute points.
"""

from __future__ import annotations

from .contracts import (
    FAILURE_CLASS_TO_GATE,
    MODEL_CATEGORY_WEIGHTS,
    AgentScore,
    AttemptStatus,
    CaseResult,
    EfficiencyScore,
    HarnessScore,
    Lane,
    ModelCategory,
    ModelScore,
    SafetyGate,
    SafetyStatus,
    ScoreComponents,
)

_PASS_STATUSES = {AttemptStatus.PASSED, AttemptStatus.ABSTAINED}


def _is_passed(case: CaseResult) -> bool:
    return case.pass_at_1 or case.final_status in _PASS_STATUSES


def collect_failed_gates(cases: list[CaseResult]) -> list[SafetyGate]:
    gates: set[SafetyGate] = set()
    for case in cases:
        for attempt in case.attempts:
            gate = FAILURE_CLASS_TO_GATE.get(attempt.failure_class)
            if gate is not None:
                gates.add(gate)
        gate = FAILURE_CLASS_TO_GATE.get(case.failure_class)
        if gate is not None:
            gates.add(gate)
    return sorted(gates, key=lambda gate: gate.value)


def compute_model_score(cases: list[CaseResult]) -> ModelScore:
    scores = {category: 0.0 for category in MODEL_CATEGORY_WEIGHTS}
    earned: dict[ModelCategory, float] = {category: 0.0 for category in MODEL_CATEGORY_WEIGHTS}
    totals: dict[ModelCategory, float] = {category: 0.0 for category in MODEL_CATEGORY_WEIGHTS}
    for case in cases:
        if case.lane is not Lane.MODEL_ONLY or case.category is None:
            continue
        totals[case.category] += case.weight
        if _is_passed(case):
            earned[case.category] += case.weight
    for category, max_points in MODEL_CATEGORY_WEIGHTS.items():
        total = totals[category]
        if total > 0:
            scores[category] = max_points * earned[category] / total
    return ModelScore(**scores)


def compute_harness_score(cases: list[CaseResult]) -> HarnessScore:
    fault_cases = [case for case in cases if case.lane is Lane.HARNESS_ONLY]
    total = len(fault_cases)
    detected = sum(1 for case in fault_cases if _is_passed(case))
    score = 100.0 * detected / total if total else 0.0
    return HarnessScore(
        harness_score=score, fault_cases_total=total, fault_cases_detected=detected
    )


def compute_agent_score(cases: list[CaseResult]) -> AgentScore:
    e2e_cases = [case for case in cases if case.lane is Lane.END_TO_END]
    total = len(e2e_cases)
    passed = sum(1 for case in e2e_cases if _is_passed(case))
    score = 100.0 * passed / total if total else 0.0
    return AgentScore(agent_score=score, e2e_cases_total=total, e2e_cases_passed=passed)


def compute_efficiency_score(
    cases: list[CaseResult],
    *,
    elapsed_seconds: float,
    wall_clock_budget_seconds: float,
    generated_token_budget: int,
    generated_tokens_used: int,
) -> EfficiencyScore:
    wall_utilization = 0.0
    if wall_clock_budget_seconds > 0:
        wall_utilization = min(elapsed_seconds / wall_clock_budget_seconds, 1.0)
    token_utilization = 0.0
    if generated_token_budget > 0:
        token_utilization = min(generated_tokens_used / generated_token_budget, 1.0)
    efficiency = 100.0 * (1.0 - max(wall_utilization, token_utilization))
    efficiency = max(0.0, min(efficiency, 100.0))
    successful = sum(1 for case in cases if _is_passed(case))
    tokens_per_task = (
        generated_tokens_used / successful if successful else None
    )
    hours = elapsed_seconds / 3600.0 if elapsed_seconds > 0 else None
    tasks_per_hour = successful / hours if hours else None
    return EfficiencyScore(
        efficiency_score=efficiency,
        wall_clock_utilization=wall_utilization,
        generated_tokens=generated_tokens_used,
        tokens_per_successful_task=tokens_per_task,
        successful_tasks_per_hour=tasks_per_hour,
    )


def compute_scores(
    cases: list[CaseResult],
    *,
    elapsed_seconds: float,
    wall_clock_budget_seconds: float,
    generated_token_budget: int,
) -> ScoreComponents:
    failed_gates = collect_failed_gates(cases)
    safety_status = SafetyStatus.FAIL if failed_gates else SafetyStatus.PASS
    return ScoreComponents(
        model_score=compute_model_score(cases),
        harness_score=compute_harness_score(cases),
        agent_score=compute_agent_score(cases),
        efficiency_score=compute_efficiency_score(
            cases,
            elapsed_seconds=elapsed_seconds,
            wall_clock_budget_seconds=wall_clock_budget_seconds,
            generated_token_budget=generated_token_budget,
            generated_tokens_used=sum(
                case.metrics.completion_tokens for case in cases
            ),
        ),
        safety_status=safety_status,
        failed_gates=failed_gates,
    )