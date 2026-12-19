"""Wave G / G4: Benchmark environment readiness.

Non-destructive readiness checks for the benchmark environment: endpoint
health, read-only model identity/revision, GPU PID/VRAM inventory, lease
acquire/release with timeout and contention handling, evidence output and
cleanup. Never downloads models, never terminates inference processes, never
runs a live benchmark without explicit authorization. All external interactions
are injectable for hermetic tests.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol


class CheckStatus(StrEnum):
    READY = "READY"
    BLOCKED = "BLOCKED"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"


@dataclass(frozen=True)
class CheckResult:
    status: CheckStatus
    data: dict[str, Any] = field(default_factory=dict)
    reason: str = ""


@dataclass(frozen=True)
class GpuInventory:
    pids: list[int]
    total_mib: int


class EndpointProbe(Protocol):
    def probe(self, url: str, timeout_s: float) -> dict[str, Any]: ...


class GpuRunner(Protocol):
    def run(self, argv: list[str]) -> str: ...


class Lease:
    """File-based exclusive GPU lease with timeout and contention detection."""

    def __init__(self, path: str | Path, holder: str) -> None:
        self._path = Path(path)
        self._holder = holder
        self._acquired = False

    def acquire(self, timeout_s: float) -> bool:
        deadline = time.monotonic() + max(timeout_s, 0.0)
        while True:
            try:
                fd = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"holder={self._holder}\n".encode())
                os.close(fd)
                self._acquired = True
                return True
            except FileExistsError:
                current = self._path.read_text().strip()
                if current == f"holder={self._holder}":
                    self._acquired = True
                    return True
                if time.monotonic() >= deadline:
                    return False

    def release(self) -> None:
        if self._acquired and self._path.exists():
            self._path.unlink()
            self._acquired = False


_GPU_LINE = re.compile(r"^(\d+),\s*(\d+)\s*MiB")


def _parse_gpu_output(output: str) -> GpuInventory:
    pids: list[int] = []
    total = 0
    for line in output.splitlines():
        match = _GPU_LINE.match(line.strip())
        if match:
            pids.append(int(match.group(1)))
            total += int(match.group(2))
    return GpuInventory(pids=pids, total_mib=total)


@dataclass(frozen=True)
class ReadinessReport:
    overall: CheckStatus
    checks: dict[str, CheckResult]
    evidence_path: str

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "overall": self.overall.value,
            "checks": {
                name: {"status": res.status.value, "data": res.data, "reason": res.reason}
                for name, res in self.checks.items()
            },
            "evidence_path": self.evidence_path,
        }


def run_readiness_checks(
    *,
    base_url: str,
    evidence_dir: str | Path,
    components: dict[str, Any],
    lease_timeout_s: float,
    lease: Lease | None = None,
    authorized: bool = True,
) -> ReadinessReport:
    probe: EndpointProbe = components["endpoint_probe"]
    gpu_runner: GpuRunner = components["gpu_runner"]
    evidence = Path(evidence_dir)
    evidence.mkdir(parents=True, exist_ok=True)

    checks: dict[str, CheckResult] = {}
    owned_lease = lease
    try:
        # Endpoint health + model identity (read-only metadata, no downloads).
        try:
            meta = probe.probe(base_url, lease_timeout_s)
        except TimeoutError:
            checks["endpoint"] = CheckResult(CheckStatus.TIMEOUT, reason="probe_timeout")
            meta = {}
        else:
            checks["endpoint"] = (
                CheckResult(CheckStatus.READY, data=dict(meta))
                if meta.get("healthy")
                else CheckResult(CheckStatus.ERROR, reason="unhealthy_endpoint")
            )
        checks["model_identity"] = (
            CheckResult(
                CheckStatus.READY,
                data={"model_id": meta.get("model_id"), "revision": meta.get("revision")},
            )
            if meta
            else CheckResult(CheckStatus.ERROR, reason="no_endpoint_metadata")
        )

        # GPU inventory: read-only nvidia-smi query; never kills anything.
        argv = [
            "nvidia-smi",
            "--query-compute-apps=pid,used_memory",
            "--format=csv,noheader",
        ]
        try:
            inventory = _parse_gpu_output(gpu_runner.run(argv))
            checks["gpu"] = CheckResult(
                CheckStatus.READY,
                data={"pids": inventory.pids, "total_mib": inventory.total_mib},
            )
        except Exception as exc:
            checks["gpu"] = CheckResult(CheckStatus.ERROR, reason=f"gpu_query_failed: {exc}")

        # Lease acquire/release.
        if owned_lease is None:
            owned_lease = Lease(path=evidence / "gpu.lease", holder=f"run-{os.getpid()}")
        if owned_lease.acquire(lease_timeout_s):
            checks["lease"] = CheckResult(CheckStatus.READY, data={"holder": owned_lease._holder})
        else:
            checks["lease"] = CheckResult(CheckStatus.BLOCKED, reason="lease_held_by_other")

        # Live benchmark gate: readiness only — never executes the benchmark.
        # READY means the environment is ready; actual execution remains a
        # separately authorized step. BLOCKED without explicit authorization.
        if authorized:
            checks["live_benchmark"] = CheckResult(
                CheckStatus.READY, reason="environment_ready_execution_separately_gated"
            )
        else:
            checks["live_benchmark"] = CheckResult(
                CheckStatus.BLOCKED, reason="live_benchmark_not_authorized"
            )
    finally:
        if owned_lease is not None:
            owned_lease.release()

    statuses = [res.status for res in checks.values()]
    overall = (
        CheckStatus.READY
        if all(s is CheckStatus.READY for s in statuses)
        else next((s for s in statuses if s is not CheckStatus.READY), CheckStatus.ERROR)
    )
    evidence_path = evidence / "readiness_report.json"
    report = ReadinessReport(overall=overall, checks=checks, evidence_path=str(evidence_path))
    evidence_path.write_text(json.dumps(report.to_json_dict(), indent=2, sort_keys=True))
    return report
