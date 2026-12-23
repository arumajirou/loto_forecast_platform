"""OPC-06 Independent Judge integration tests (TDD, written first)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from loto.harness.context.judge import (
    FindingRecord,
    JudgeError,
    JudgeOutcome,
    JudgePacket,
    JudgeService,
    JudgeVerdict,
    TestRunRecord,
)
from loto.harness.security import sha256_text

BASE = "a" * 40
HEAD = "b" * 40
DIFF = b"diff --git a/x b/x\n+line\n"
IMPL = "agent-implementer"
JUDGE = "agent-judge"


def packet(**overrides) -> JudgePacket:
    fields: dict = {
        "spec_sha256": sha256_text("spec"),
        "base_sha": BASE,
        "head_sha": HEAD,
        "diff_sha256": sha256_text(DIFF.decode()),
        "diff": DIFF,
        "test_runs": [
            TestRunRecord(
                command="pytest tests/harness -q", exit_code=0, output_sha256=sha256_text("out")
            )
        ],
        "scanner_reports": ["security-scan:PASS"],
        "findings": [],
    }
    fields.update(overrides)
    return JudgePacket.model_validate(fields)


def verdict(outcome: JudgeOutcome = JudgeOutcome.ACCEPT, submitter: str = JUDGE) -> JudgeVerdict:
    return JudgeVerdict(outcome=outcome, submitter=submitter, rationale="reviewed")


def make_service() -> JudgeService:
    return JudgeService(implementer=IMPL, judge=JUDGE)


def test_accept_with_full_evidence() -> None:
    result = make_service().review(packet(), verdict(JudgeOutcome.ACCEPT))
    assert result.outcome is JudgeOutcome.ACCEPT


def test_missing_diff_blocks() -> None:
    result = make_service().review(packet(diff=None, diff_sha256=None), verdict())
    assert result.outcome is JudgeOutcome.BLOCKED
    assert result.reason == "DIFF_MISSING"


def test_diff_spec_mismatch_blocks() -> None:
    forged = packet(diff_sha256=sha256_text("different diff"))
    result = make_service().review(forged, verdict())
    assert result.outcome is JudgeOutcome.BLOCKED
    assert result.reason == "DIFF_SPEC_MISMATCH"


def test_implementer_write_attempt_rejected() -> None:
    with pytest.raises(JudgeError) as exc:
        make_service().review(packet(), verdict(submitter=IMPL))
    assert "UNAUTHORIZED_VERDICT" in str(exc.value)


def test_forged_pass_rejected_when_tests_fail() -> None:
    failing = packet(
        test_runs=[
            TestRunRecord(command="pytest t -q", exit_code=1, output_sha256=sha256_text("out"))
        ]
    )
    result = make_service().review(failing, verdict(JudgeOutcome.ACCEPT))
    assert result.outcome is JudgeOutcome.REJECT
    assert result.reason == "FORGED_PASS"


def test_missing_test_evidence_blocks() -> None:
    result = make_service().review(packet(test_runs=[]), verdict())
    assert result.outcome is JudgeOutcome.BLOCKED
    assert result.reason == "MISSING_TEST_EVIDENCE"


def test_critical_finding_blocks_accept() -> None:
    finding = FindingRecord(severity="critical", summary="leakage", evidence_ref="ev-1")
    result = make_service().review(packet(findings=[finding]), verdict(JudgeOutcome.ACCEPT))
    assert result.outcome is JudgeOutcome.BLOCKED
    assert result.reason == "CRITICAL_FINDING"


def test_finding_requires_evidence_link() -> None:
    with pytest.raises((JudgeError, ValueError)):
        FindingRecord(severity="high", summary="x", evidence_ref="")


def test_request_repair_outcome_passes_through() -> None:
    result = make_service().review(packet(), verdict(JudgeOutcome.REQUEST_REPAIR))
    assert result.outcome is JudgeOutcome.REQUEST_REPAIR


def test_packet_is_immutable() -> None:
    pkt = packet()
    with pytest.raises(ValidationError):
        pkt.head_sha = "c" * 40  # type: ignore[misc]
