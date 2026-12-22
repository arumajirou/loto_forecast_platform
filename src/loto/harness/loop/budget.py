"""Shared in-process budget for bounded engineering sessions."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from threading import Lock
from typing import Literal

BudgetKind = Literal["repair", "skill", "transient", "experiment"]


@dataclass(frozen=True)
class SessionBudget:
    max_repairs: int = 20
    max_task_repairs: int = 5
    max_skill_improvements: int = 3
    max_transient_retries: int = 2
    max_experiments: int = 12
    max_wall_seconds: int = 7200
    _started: float = field(default_factory=time.monotonic, init=False)
    _lock: Lock = field(default_factory=Lock, init=False, repr=False)
    _counts: dict[str, int] = field(default_factory=dict, init=False)
    _task_repairs: dict[str, int] = field(default_factory=dict, init=False)
    _transient: dict[str, int] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        limits = (
            (self.max_repairs, 20),
            (self.max_task_repairs, 5),
            (self.max_skill_improvements, 3),
            (self.max_transient_retries, 2),
            (self.max_experiments, 12),
            (self.max_wall_seconds, 7200),
        )
        if any(type(value) is not int or not 1 <= value <= cap for value, cap in limits):
            raise ValueError("budget exceeds policy bounds")

    @property
    def deadline(self) -> float:
        return self._started + self.max_wall_seconds

    def _reserve_repair(self, task_id: str, current: int) -> bool:
        per_task = self._task_repairs.get(task_id, 0)
        if current >= self.max_repairs or per_task >= self.max_task_repairs:
            return False
        self._task_repairs[task_id] = per_task + 1
        return True

    def _reserve_transient(self, task_id: str) -> bool:
        per_task = self._transient.get(task_id, 0)
        if per_task >= self.max_transient_retries:
            return False
        self._transient[task_id] = per_task + 1
        return True

    def _reserve_simple(self, current: int, limit: int) -> bool:
        return current < limit

    def _reserve_kind(self, kind: BudgetKind, task_id: str, current: int) -> bool:
        if kind == "repair":
            return self._reserve_repair(task_id, current)
        if kind == "transient":
            return self._reserve_transient(task_id)
        if kind == "skill":
            return self._reserve_simple(current, self.max_skill_improvements)
        if kind == "experiment":
            return self._reserve_simple(current, self.max_experiments)
        raise ValueError("unknown budget kind")

    def reserve(self, kind: BudgetKind, task_id: str) -> bool:
        if not task_id.strip():
            raise ValueError("empty task ID")
        with self._lock:
            if time.monotonic() >= self.deadline:
                return False
            current = self._counts.get(kind, 0)
            if not self._reserve_kind(kind, task_id, current):
                return False
            self._counts[kind] = current + 1
            return True

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "version": 1,
                "saved_at": time.time(),
                "limits": {
                    "max_repairs": self.max_repairs,
                    "max_task_repairs": self.max_task_repairs,
                    "max_skill_improvements": self.max_skill_improvements,
                    "max_transient_retries": self.max_transient_retries,
                    "max_experiments": self.max_experiments,
                    "max_wall_seconds": self.max_wall_seconds,
                },
                "counts": dict(self._counts),
                "task_repairs": dict(self._task_repairs),
                "transient": dict(self._transient),
                "remaining_seconds": max(0.0, self.deadline - time.monotonic()),
            }

    @classmethod
    def restore(cls, snapshot: dict[str, object]) -> SessionBudget:
        """Restore a trusted snapshot without replenishing consumed time or counts."""
        if snapshot.get("version") != 1:
            raise ValueError("unsupported budget snapshot")
        limits = snapshot.get("limits")
        expected = {
            "max_repairs",
            "max_task_repairs",
            "max_skill_improvements",
            "max_transient_retries",
            "max_experiments",
            "max_wall_seconds",
        }
        if not isinstance(limits, dict) or set(limits) != expected:
            raise ValueError("invalid budget limits")
        budget = cls(**limits)

        def counters(key: str) -> dict[str, int]:
            values = snapshot.get(key)
            if not isinstance(values, dict) or any(
                not isinstance(k, str) or not k.strip() or type(v) is not int or v < 1
                for k, v in values.items()
            ):
                raise ValueError("invalid budget counters")
            return dict(values)

        counts = counters("counts")
        repairs = counters("task_repairs")
        transient = counters("transient")
        if (
            set(counts) - {"repair", "skill", "transient", "experiment"}
            or counts.get("repair", 0) != sum(repairs.values())
            or counts.get("transient", 0) != sum(transient.values())
            or counts.get("repair", 0) > budget.max_repairs
            or any(v > budget.max_task_repairs for v in repairs.values())
            or any(v > budget.max_transient_retries for v in transient.values())
            or counts.get("skill", 0) > budget.max_skill_improvements
            or counts.get("experiment", 0) > budget.max_experiments
        ):
            raise ValueError("inconsistent budget counters")
        remaining = snapshot.get("remaining_seconds")
        saved_at = snapshot.get("saved_at")
        if (
            not isinstance(remaining, (int, float))
            or isinstance(remaining, bool)
            or not math.isfinite(remaining)
            or not 0 <= remaining <= budget.max_wall_seconds
            or not isinstance(saved_at, (int, float))
            or isinstance(saved_at, bool)
            or not math.isfinite(saved_at)
            or saved_at <= 0
            or saved_at > time.time()
        ):
            raise ValueError("invalid budget timestamp")
        left = max(0.0, remaining - (time.time() - saved_at))
        object.__setattr__(budget, "_started", time.monotonic() - (budget.max_wall_seconds - left))
        budget._counts.update(counts)
        budget._task_repairs.update(repairs)
        budget._transient.update(transient)
        return budget
