"""Adapt existing HF audit reports into non-executable research candidates."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from .discovery import SourceKey
from .registry_model import ResearchSourceRegistry


@dataclass(frozen=True)
class HFCandidate:
    source: SourceKey
    revision: str
    relation: Literal["NEW_REPOSITORY", "NEW_REVISION", "EXISTING_REVISION"]
    blockers: tuple[str, ...]
    runtime_certified: bool = False


def candidates_from_audit(
    report: dict[str, Any],
    registry: ResearchSourceRegistry,
) -> tuple[HFCandidate, ...]:
    """Consume audit_hf_models.py schema v1; do not load or fetch model weights."""
    if report.get("schema_version") != 1 or report.get("status") != "PASS":
        raise ValueError("complete successful metadata audit required")
    rows = report.get("results")
    if not isinstance(rows, list) or not rows or len(rows) > 60:
        raise ValueError("invalid audit result count")
    if (
        report.get("expected_models") != len(rows)
        or report.get("audited_models") != len(rows)
        or report.get("failed_models") != 0
        or report.get("errors") != []
    ):
        raise ValueError("inconsistent audit summary")
    existing: dict[SourceKey, set[str]] = {}
    for record in registry.records:
        repo = record.official_model_repository
        if isinstance(repo, str) or not repo.url.startswith("https://huggingface.co/"):
            continue
        key = SourceKey("huggingface", repo.url)
        existing.setdefault(key, set()).add(record.model_revision)
    seen: set[tuple[SourceKey, str]] = set()
    candidates = []
    for row in rows:
        key = SourceKey("huggingface", row["repo_id"])
        revision = row["revision"]
        if not isinstance(revision, str) or not re.fullmatch(
            r"[0-9a-f]{40}|[0-9a-f]{64}", revision
        ):
            raise ValueError("unpinned audit revision")
        if row.get("source") != f"https://huggingface.co/{key.identifier}/tree/{revision}":
            raise ValueError("audit source identity mismatch")
        identity = (key, revision)
        if identity in seen:
            raise ValueError("duplicate audit identity")
        seen.add(identity)
        relation: Literal["NEW_REPOSITORY", "NEW_REVISION", "EXISTING_REVISION"]
        if key not in existing:
            relation = "NEW_REPOSITORY"
        elif revision in existing[key]:
            relation = "EXISTING_REVISION"
        else:
            relation = "NEW_REVISION"
        blockers = [
            "LICENSE_REVIEW_REQUIRED",
            "RUNTIME_NOT_CERTIFIED",
            "CAPABILITY_NOT_CERTIFIED",
            "ARTIFACT_HASH_NOT_VERIFIED",
        ]
        for name in ("private", "gated_required", "disabled", "trust_remote_code_candidate"):
            if row.get(name) is not False:
                blockers.append(name.upper() + "_REVIEW_REQUIRED")
        candidates.append(HFCandidate(key, revision, relation, tuple(blockers)))
    return tuple(candidates)
