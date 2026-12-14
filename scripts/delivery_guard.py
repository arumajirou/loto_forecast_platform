"""Fail-closed preflight policy. No network calls or Git mutations."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

CANONICAL = "arumajirou/loto_forecast_platform"
BRANCH = "feat/unified-acceptance-delivery"
REMOTES = frozenset({
    f"https://github.com/{CANONICAL}",
    f"https://github.com/{CANONICAL}.git",
    f"git@github.com:{CANONICAL}.git",
    f"ssh://git@github.com/{CANONICAL}.git",
})


@dataclass(frozen=True)
class Evidence:
    actions_disabled: bool
    current_runner_safe: bool
    scanner_passed: bool
    scope_approved: bool
    targeted_tests_passed: bool
    permanent_isolation: bool = False
    independent_judge: bool = False
    final_quality_passed: bool = False
    formal_acceptance_passed: bool = False
    merge_approved: bool = False


def check_delivery(
    fetch_urls: Sequence[str],
    push_urls: Sequence[str],
    *,
    branch: str,
    head: str,
    approved_head: str,
    base: str,
    approved_base: str,
    candidate_digest: str,
    scanned_digest: str,
    pr_number: int,
    is_draft: bool,
    phase: Literal["draft", "merge"],
    evidence: Evidence,
) -> None:
    """Evaluate supplied evidence, not its provenance; caller must verify facts live."""
    if len(fetch_urls) != 1 or len(push_urls) != 1:
        raise ValueError("exactly one fetch and push destination required")
    if fetch_urls[0] not in REMOTES or push_urls[0] not in REMOTES:
        raise ValueError("noncanonical repository")
    if branch != BRANCH or pr_number != 441:
        raise ValueError("unapproved PR or branch")
    for actual, expected, size in (
        (head, approved_head, 40),
        (base, approved_base, 40),
        (candidate_digest, scanned_digest, 64),
    ):
        if not re.fullmatch(rf"[0-9a-f]{{{size}}}", expected) or actual != expected:
            raise ValueError("revision or candidate digest mismatch")
    if any(value is not True for value in (
        evidence.actions_disabled,
        evidence.current_runner_safe,
        evidence.scanner_passed,
        evidence.scope_approved,
        evidence.targeted_tests_passed,
    )):
        raise ValueError("required current evidence missing")
    if phase == "draft":
        if is_draft is not True:
            raise ValueError("draft exception requires existing draft PR")
    elif phase == "merge":
        if is_draft is not False or any(value is not True for value in (
            evidence.permanent_isolation,
            evidence.independent_judge,
            evidence.final_quality_passed,
            evidence.formal_acceptance_passed,
            evidence.merge_approved,
        )):
            raise ValueError("final merge gate incomplete")
    else:
        raise ValueError("unknown delivery phase")
