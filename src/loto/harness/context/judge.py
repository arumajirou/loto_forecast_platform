"""OPC-06 independent judge integration.

The judge receives a frozen evidence packet (spec hash, exact base/head SHAs,
diff, test outputs with exit codes, scanner reports, linked findings) and may
not be altered by the implementation agent. Verdicts submitted by anyone other
than the assigned judge identity are rejected. Acceptance is blocked when
mandatory evidence is missing, the diff does not match the declared hash,
tests did not actually pass (forged PASS), or a critical finding is open.
Model-generated statements are never trusted without command output evidence.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..errors import HarnessError
from ..security import sha256_text

_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA64_RE = re.compile(r"^[0-9a-f]{64}$")


class JudgeError(HarnessError):
    """Raised on an unauthorized or structurally invalid judge interaction."""


class JudgeOutcome(StrEnum):
    ACCEPT = "ACCEPT"
    REQUEST_REPAIR = "REQUEST_REPAIR"
    REJECT = "REJECT"
    BLOCKED = "BLOCKED"


Severity = Literal["low", "medium", "high", "critical"]


class TestRunRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    __test__ = False

    command: str = Field(min_length=1)
    exit_code: int
    output_sha256: str

    @model_validator(mode="after")
    def _validate(self) -> TestRunRecord:
        if not _SHA64_RE.match(self.output_sha256):
            raise ValueError("output_sha256 must be 64-char lowercase hex")
        return self


class FindingRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    __test__ = False

    severity: Severity
    summary: str = Field(min_length=1)
    evidence_ref: str = Field(min_length=1)


class JudgePacket(BaseModel):
    """Frozen, read-only evidence bundle handed to the independent judge."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    __test__ = False

    schema_version: str = Field(default="1.0", pattern=r"^1\.0$")
    spec_sha256: str
    base_sha: str
    head_sha: str
    diff_sha256: str | None = None
    diff: bytes | None = None
    test_runs: list[TestRunRecord] = Field(default_factory=list)
    scanner_reports: list[str] = Field(default_factory=list)
    findings: list[FindingRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate(self) -> JudgePacket:
        if not _SHA64_RE.match(self.spec_sha256):
            raise ValueError("spec_sha256 must be 64-char lowercase hex")
        for name in ("base_sha", "head_sha"):
            if not _SHA40_RE.match(getattr(self, name)):
                raise ValueError(f"{name} must be 40-char lowercase hex")
        if self.diff_sha256 is not None and not _SHA64_RE.match(self.diff_sha256):
            raise ValueError("diff_sha256 must be 64-char lowercase hex")
        if (self.diff is None) != (self.diff_sha256 is None):
            raise ValueError("diff and diff_sha256 must be provided together")
        return self


class JudgeVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    __test__ = False

    outcome: JudgeOutcome
    submitter: str = Field(min_length=1)
    rationale: str = Field(default="", max_length=2000)


class ReviewResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: JudgeOutcome
    reason: str | None = None


class JudgeService:
    """Enforces judge independence, evidence completeness and fail-closed acceptance."""

    def __init__(self, implementer: str, judge: str) -> None:
        if not implementer.strip() or not judge.strip():
            raise ValueError("judge identities required")
        if implementer == judge:
            raise ValueError("judge identity must differ from implementer")
        self._implementer = implementer
        self._judge = judge

    def review(self, packet: JudgePacket, verdict: JudgeVerdict) -> ReviewResult:
        if verdict.submitter != self._judge:
            raise JudgeError("UNAUTHORIZED_VERDICT: judge result cannot be altered by implementer")
        if packet.diff is None or packet.diff_sha256 is None:
            return ReviewResult(outcome=JudgeOutcome.BLOCKED, reason="DIFF_MISSING")
        actual = sha256_text(packet.diff.decode("utf-8", errors="replace"))
        if actual != packet.diff_sha256:
            return ReviewResult(outcome=JudgeOutcome.BLOCKED, reason="DIFF_SPEC_MISMATCH")
        if not packet.test_runs:
            return ReviewResult(outcome=JudgeOutcome.BLOCKED, reason="MISSING_TEST_EVIDENCE")
        if verdict.outcome is JudgeOutcome.ACCEPT:
            if any(run.exit_code != 0 for run in packet.test_runs):
                return ReviewResult(outcome=JudgeOutcome.REJECT, reason="FORGED_PASS")
            if any(f.severity == "critical" for f in packet.findings):
                return ReviewResult(outcome=JudgeOutcome.BLOCKED, reason="CRITICAL_FINDING")
        return ReviewResult(outcome=verdict.outcome)
