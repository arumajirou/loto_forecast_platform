"""Shared in-process budget for bounded engineering sessions."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from threading import Lock
from typing import Literal

BudgetKind = Literal["repair", "skill", "transient", "experiment"]


@dataclass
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
            (self.max_repairs, 20), (self.max_task_repairs, 5),
            (self.max_skill_improvements, 3), (self.max_transient_retries, 2),
            (self.max_experiments, 12), (self.max_wall_seconds, 7200),
        )
        if any(type(value) is not int or not 1 <= value <= cap for value, cap in limits):
            raise ValueError("budget exceeds policy bounds")

    @property
    def deadline(self) -> float:
        return self._started + self.max_wall_seconds

    def reserve(self, kind: BudgetKind, task_id: str) -> bool:
        if not task_id.strip():
            raise ValueError("empty task ID")
        with self._lock:
            if time.monotonic() >= self.deadline:
                return False
            current = self._counts.get(kind, 0)
            if kind == "repair":
                per_task = self._task_repairs.get(task_id, 0)
                if current >= self.max_repairs or per_task >= self.max_task_repairs:
                    return False
                self._task_repairs[task_id] = per_task + 1
            elif kind == "transient":
                per_task = self._transient.get(task_id, 0)
                if per_task >= self.max_transient_retries:
                    return False
                self._transient[task_id] = per_task + 1
            elif kind == "skill":
                if current >= self.max_skill_improvements:
                    return False
            elif kind == "experiment":
                if current >= self.max_experiments:
                    return False
            else:
                raise ValueError("unknown budget kind")
            self._counts[kind] = current + 1
            return True

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "counts": dict(self._counts),
                "task_repairs": dict(self._task_repairs),
                "transient": dict(self._transient),
                "remaining_seconds": max(0.0, self.deadline - time.monotonic()),
            }
