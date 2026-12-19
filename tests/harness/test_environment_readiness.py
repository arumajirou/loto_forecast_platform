"""Wave G / G4: Benchmark environment readiness — failing tests first (TDD RED)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from loto.harness.benchmark.environment_readiness import (
    CheckStatus,
    Lease,
    ReadinessReport,
    run_readiness_checks,
)


class FakeEndpoint:
    def __init__(self, healthy: bool = True, raise_timeout: bool = False) -> None:
        self.healthy = healthy
        self.raise_timeout = raise_timeout
        self.calls = 0

    def probe(self, url: str, timeout_s: float) -> dict[str, Any]:
        self.calls += 1
        if self.raise_timeout:
            raise TimeoutError(f"probe of {url} exceeded {timeout_s}s")
        return {"healthy": self.healthy, "model_id": "test-model", "revision": "rev1"}


class FakeGpuRunner:
    def __init__(self, output: str = "3797992, 14745 MiB\n") -> None:
        self.output = output
        self.commands: list[list[str]] = []

    def run(self, argv: list[str]) -> str:
        self.commands.append(argv)
        return self.output


def make_checks(endpoint: FakeEndpoint | None = None, gpu: FakeGpuRunner | None = None) -> dict:
    return {
        "endpoint_probe": endpoint or FakeEndpoint(),
        "gpu_runner": gpu or FakeGpuRunner(),
    }


def test_all_ready(tmp_path: Path) -> None:
    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(),
        lease_timeout_s=1.0,
    )
    assert isinstance(report, ReadinessReport)
    assert report.overall == CheckStatus.READY
    assert report.checks["endpoint"].status is CheckStatus.READY
    assert report.checks["gpu"].status is CheckStatus.READY


def test_gpu_inventory_parses_pid_vram(tmp_path: Path) -> None:
    gpu = FakeGpuRunner("3797992, 14745 MiB\n")
    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(gpu=gpu),
        lease_timeout_s=1.0,
    )
    data = report.checks["gpu"].data
    assert data["pids"] == [3797992]
    assert data["total_mib"] == 14745
    # Non-destructive: only read-only nvidia-smi invocations, never kill.
    assert all("kill" not in " ".join(c) for c in gpu.commands)


def test_endpoint_timeout_recorded_not_raised(tmp_path: Path) -> None:
    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(endpoint=FakeEndpoint(raise_timeout=True)),
        lease_timeout_s=1.0,
    )
    assert report.checks["endpoint"].status is CheckStatus.TIMEOUT
    assert report.overall is not CheckStatus.READY


def test_lease_contention_blocked(tmp_path: Path) -> None:
    lease_path = tmp_path / "gpu.lease"
    lease_path.write_text("holder=squatter\n")
    lease = Lease(path=lease_path, holder="other")
    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(),
        lease_timeout_s=0.0,
        lease=lease,
    )
    assert report.checks["lease"].status is CheckStatus.BLOCKED
    assert report.overall is not CheckStatus.READY


def test_lease_acquired_and_released(tmp_path: Path) -> None:
    lease_path = tmp_path / "gpu.lease"
    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(),
        lease_timeout_s=1.0,
    )
    assert report.checks["lease"].status is CheckStatus.READY
    assert not lease_path.exists()  # released on cleanup


def test_evidence_written(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=evidence,
        components=make_checks(),
        lease_timeout_s=1.0,
    )
    assert (evidence / "readiness_report.json").exists()
    assert report.evidence_path == str(evidence / "readiness_report.json")


def test_no_live_benchmark_without_authorization(tmp_path: Path) -> None:
    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(),
        lease_timeout_s=1.0,
        authorized=False,
    )
    assert report.checks["live_benchmark"].status is CheckStatus.BLOCKED
    assert report.checks["live_benchmark"].reason  # honest reason


def test_no_model_download(tmp_path: Path) -> None:
    gpu = FakeGpuRunner()
    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(gpu=gpu),
        lease_timeout_s=1.0,
    )
    joined = " ".join(" ".join(c) for c in gpu.commands)
    assert "download" not in joined.lower()
    assert report.checks["model_identity"].status is CheckStatus.READY


def test_cleanup_releases_lease_on_failure(tmp_path: Path) -> None:
    lease = Lease(path=tmp_path / "gpu.lease", holder="other")
    run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(endpoint=FakeEndpoint(raise_timeout=True)),
        lease_timeout_s=1.0,
        lease=lease,
    )
    # Lease file must not linger after the run even when a check failed.
    assert not (tmp_path / "gpu.lease").exists()


def test_model_identity_readonly(tmp_path: Path) -> None:
    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(),
        lease_timeout_s=1.0,
    )
    data = report.checks["model_identity"].data
    assert data["model_id"] == "test-model"
    assert data["revision"] == "rev1"


def test_report_serializable(tmp_path: Path) -> None:
    import json

    report = run_readiness_checks(
        base_url="http://fake",
        evidence_dir=tmp_path,
        components=make_checks(),
        lease_timeout_s=1.0,
    )
    doc = report.to_json_dict()
    assert json.loads(json.dumps(doc))["overall"] == "READY"
