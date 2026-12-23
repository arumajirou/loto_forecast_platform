"""Durable bounded discovery steps; caller supplies a private single-writer directory."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from loto.basicts_campaign.provenance import (
    atomic_write_bytes,
    canonical_json_bytes,
    sha256_bytes,
)

from .discovery import DiscoveryBudget, SourceKey


class TransientDiscoveryError(OSError):
    """Adapter-classified temporary failure, including HTTP 429."""

    def __init__(self, retry_after: float = 0.0) -> None:
        if not math.isfinite(retry_after) or retry_after < 0:
            raise ValueError("invalid retry delay")
        self.retry_after = retry_after
        super().__init__("transient discovery failure")


def _save(path: Path, state: dict[str, Any]) -> str:
    raw = canonical_json_bytes(state) + b"\n"
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("discovery checkpoint too large")
    atomic_write_bytes(path, raw)
    return sha256_bytes(raw)


_DEFAULT_BUDGET = DiscoveryBudget()


def advance_discovery(
    path: Path,
    seeds: tuple[SourceKey, ...],
    expand: Callable[[SourceKey], Iterable[SourceKey]],
    *,
    budget: DiscoveryBudget = _DEFAULT_BUDGET,
    expected_digest: str | None = None,
    now: Callable[[], float] = time.time,
) -> tuple[dict[str, Any], str]:
    """Process at most one attempt. No sleeping, downloads or experiment execution.

    The prior digest must be retained independently. The callback must enforce
    network timeouts and disable implicit retries. A crash after attempt reservation
    consumes that attempt; the caller can inspect the checkpoint before resuming.
    """
    if any(p.is_symlink() for p in (path.absolute(), *path.absolute().parents)):
        raise ValueError("symlink discovery checkpoint")
    if not path.parent.is_dir():
        raise ValueError("private checkpoint directory required")
    if len(seeds) > budget.max_sources:
        raise ValueError("too many discovery seeds")
    seed_records = [asdict(key) for key in dict.fromkeys(seeds)]
    manifest = {"version": 1, "budget": asdict(budget), "seeds": seed_records}
    if path.exists():
        if expected_digest is None or not path.is_file():
            raise ValueError("trusted checkpoint digest required")
        with path.open("rb") as stream:
            raw = stream.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024 or sha256_bytes(raw) != expected_digest:
            raise ValueError("checkpoint integrity failure")
        state = json.loads(raw)
        if state["manifest"] != manifest:
            raise ValueError("discovery manifest changed")
    else:
        if expected_digest is not None:
            raise ValueError("checkpoint missing")
        state = {
            "manifest": manifest,
            "visited": [],
            "failures": [],
            "pending": [
                {"key": key, "depth": 0, "attempts": 0, "retry_at": 0.0} for key in seed_records
            ],
            "status": "READY",
            "truncated": False,
            "requests": 0,
        }
    pending = state["pending"]
    visited = state["visited"]
    if not pending or len(visited) >= budget.max_sources:
        state["status"] = "SOURCE_BUDGET" if pending else "EXHAUSTED"
        return state, _save(path, state)
    item = pending[0]
    key = SourceKey(**item["key"])
    timestamp = now()
    if not math.isfinite(timestamp):
        raise ValueError("invalid clock")
    if item["retry_at"] > timestamp:
        state["status"] = "RETRY_WAIT"
        return state, _save(path, state)
    if item["attempts"] >= 3:
        state["failures"].append(item["key"])
    elif item["depth"] < budget.max_depth:
        item["attempts"] += 1
        state["requests"] += 1
        state["status"] = "ATTEMPT_RESERVED"
        _save(path, state)
        children = []
        try:
            for index, child in enumerate(expand(key)):
                if index >= budget.max_sources:
                    state["truncated"] = True
                    break
                children.append(asdict(child))
        except (TransientDiscoveryError, TimeoutError) as exc:
            if item["attempts"] < 3:
                delay = exc.retry_after if isinstance(exc, TransientDiscoveryError) else 0.0
                item["retry_at"] = timestamp + max(delay, 2 ** item["attempts"])
                state["status"] = "RETRY_WAIT"
                return state, _save(path, state)
            state["failures"].append(item["key"])
        except OSError:
            state["failures"].append(item["key"])
        else:
            scheduled = [entry["key"] for entry in pending] + visited
            for child_record in children:
                if child_record not in scheduled:
                    scheduled.append(child_record)
                    pending.append(
                        {
                            "key": child_record,
                            "depth": item["depth"] + 1,
                            "attempts": 0,
                            "retry_at": 0.0,
                        }
                    )
    visited.append(item["key"])
    pending.pop(0)
    state["status"] = (
        "SOURCE_BUDGET"
        if pending and len(visited) >= budget.max_sources
        else "READY"
        if pending
        else "EXPANSION_LIMIT"
        if state["truncated"]
        else "EXHAUSTED"
    )
    return state, _save(path, state)
