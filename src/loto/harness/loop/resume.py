"""Authenticated-by-external-digest snapshots at quiescent scheduler boundaries."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path

from ..contracts import HarnessStatus, LoopPhase, LoopResult
from ..security import sha256_bytes
from .budget import SessionBudget
from .scheduler import ScheduledTask, validate_dag


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _graph_digest(tasks: Sequence[ScheduledTask]) -> str:
    nodes = validate_dag(tasks)
    return sha256_bytes(
        _canonical(
            [
                {
                    "task": node.task.model_dump(mode="json"),
                    "dependencies": sorted(node.dependencies),
                    "resource": node.resource,
                    "writer": node.writer,
                }
                for _, node in sorted(nodes.items())
            ]
        )
    )


def _validate_results(
    tasks: Sequence[ScheduledTask],
    results: dict[str, LoopResult],
) -> None:
    nodes = validate_dag(tasks)
    for key, result in results.items():
        if key not in nodes or result.task_id != key:
            raise ValueError("snapshot task identity mismatch")
        if result.status not in {
            HarnessStatus.VERIFIED,
            HarnessStatus.FAILED,
            HarnessStatus.BLOCKED,
        }:
            raise ValueError("nonterminal task result")
        if result.status == HarnessStatus.VERIFIED:
            if result.final_phase != LoopPhase.ACCEPT or not result.events:
                raise ValueError("verified result missing acceptance evidence")
            last = result.events[-1]
            if last.phase != LoopPhase.ACCEPT or last.status != HarnessStatus.VERIFIED:
                raise ValueError("invalid acceptance evidence")
        deps = nodes[key].dependencies
        if any(dep not in results for dep in deps):
            raise ValueError("incomplete dependency results")
        if result.status != HarnessStatus.BLOCKED and any(
            results[dep].status != HarnessStatus.VERIFIED for dep in deps
        ):
            raise ValueError("result violates dependency order")


def save_snapshot(
    path: Path,
    tasks: Sequence[ScheduledTask],
    results: dict[str, LoopResult],
    budget: SessionBudget,
    *,
    expected_head: str,
    policy_revision: str,
) -> str:
    """Caller must ensure no task is active and preserve the returned digest externally."""
    _validate_results(tasks, results)
    if not expected_head or not policy_revision:
        raise ValueError("missing revision identity")
    raw = _canonical(
        {
            "version": 1,
            "head": expected_head,
            "policy_revision": policy_revision,
            "graph_sha256": _graph_digest(tasks),
            "budget": budget.snapshot(),
            "results": {key: value.model_dump(mode="json") for key, value in results.items()},
        }
    )
    fd, name = tempfile.mkstemp(prefix=".resume-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return sha256_bytes(raw)


def load_snapshot(
    path: Path,
    tasks: Sequence[ScheduledTask],
    *,
    expected_sha256: str,
    expected_head: str,
    policy_revision: str,
) -> tuple[SessionBudget, dict[str, LoopResult]]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("invalid snapshot path")
    raw = path.read_bytes()
    if sha256_bytes(raw) != expected_sha256:
        raise ValueError("snapshot digest mismatch")
    value = json.loads(raw)
    if (
        value["version"] != 1
        or value["head"] != expected_head
        or value["policy_revision"] != policy_revision
        or value["graph_sha256"] != _graph_digest(tasks)
    ):
        raise ValueError("snapshot revision or DAG mismatch")
    results = {key: LoopResult.model_validate(result) for key, result in value["results"].items()}
    _validate_results(tasks, results)
    return SessionBudget.restore(value["budget"]), results
