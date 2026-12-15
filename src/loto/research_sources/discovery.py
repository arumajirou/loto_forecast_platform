"""Bounded, deterministic research traversal; discovery never certifies runtime."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

SourceKind = Literal["doi", "github", "huggingface", "arxiv"]


@dataclass(frozen=True)
class SourceKey:
    kind: SourceKind
    identifier: str

    def __post_init__(self) -> None:
        value = self.identifier.strip()
        if self.kind == "doi":
            value = value.lower().removeprefix("https://doi.org/").removeprefix("doi:")
            valid = re.fullmatch(r"10\.\d{4,9}/\S+", value)
        elif self.kind in {"github", "huggingface"}:
            prefix = "https://github.com/" if self.kind == "github" else "https://huggingface.co/"
            value = value.removeprefix(prefix).rstrip("/")
            if self.kind == "github":
                value = value.removesuffix(".git").lower()
            valid = re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value)
            if any(part in {".", ".."} for part in value.split("/")):
                valid = None
        elif self.kind == "arxiv":
            value = value.removeprefix("https://arxiv.org/abs/").removeprefix("arXiv:")
            valid = re.fullmatch(r"\d{4}\.\d{4,5}(v[1-9]\d*)?", value)
        else:
            raise ValueError("unknown research source kind")
        if not valid:
            raise ValueError("invalid source identity")
        object.__setattr__(self, "identifier", value)


@dataclass(frozen=True)
class DiscoveryBudget:
    max_depth: int = 3
    max_sources: int = 60
    max_experiments: int = 12

    def __post_init__(self) -> None:
        for value, limit in (
            (self.max_depth, 3),
            (self.max_sources, 60),
            (self.max_experiments, 12),
        ):
            if type(value) is not int or not 1 <= value <= limit:
                raise ValueError("research budget exceeds policy")


@dataclass(frozen=True)
class DiscoveryResult:
    visited: tuple[SourceKey, ...]
    pending: tuple[tuple[SourceKey, int], ...]
    failures: tuple[SourceKey, ...]
    stop_reason: str


_DEFAULT_BUDGET = DiscoveryBudget()


def discover(
    seeds: Iterable[SourceKey],
    expand: Callable[[SourceKey], Iterable[SourceKey]],
    *,
    budget: DiscoveryBudget = _DEFAULT_BUDGET,
) -> DiscoveryResult:
    """Breadth-first traversal with bounded attempts and canonical identities.

    The callback must impose network timeouts. Failed requests consume source
    budget. No retries, downloads or experiment execution occur here.
    """
    queue: deque[tuple[SourceKey, int]] = deque()
    scheduled: set[SourceKey] = set()
    # Bound discovery input consumption, even for a nonterminating iterable.
    for index, key in enumerate(seeds):
        if index >= budget.max_sources:
            raise ValueError("seed input exceeds source budget")
        if key not in scheduled:
            scheduled.add(key)
            queue.append((key, 0))
    visited: list[SourceKey] = []
    failures: list[SourceKey] = []
    truncated = False
    while queue and len(visited) < budget.max_sources:
        key, depth = queue.popleft()
        visited.append(key)
        if depth >= budget.max_depth:
            continue
        try:
            for index, child in enumerate(expand(key)):
                if index >= budget.max_sources:
                    truncated = True
                    break
                if child not in scheduled:
                    scheduled.add(child)
                    queue.append((child, depth + 1))
        except (OSError, TimeoutError):
            failures.append(key)
    reason = "SOURCE_BUDGET" if queue else "EXPANSION_LIMIT" if truncated else "EXHAUSTED"
    return DiscoveryResult(tuple(visited), tuple(queue), tuple(failures), reason)
