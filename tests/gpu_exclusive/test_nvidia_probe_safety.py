from __future__ import annotations

import os
import subprocess
import time

import pytest

from loto.gpu_exclusive import adapters
from loto.gpu_exclusive.adapters import AdapterError, GpuSnapshot, NvidiaSmiProbe
from loto.gpu_exclusive.models import GpuProbeConfig


def _output(monkeypatch, stdout):
    calls = []

    def run(command, **kwargs):
        calls.append(kwargs)
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(adapters.subprocess, "run", run)
    return calls


def test_probe_queries_have_bounded_timeout(monkeypatch):
    probe = NvidiaSmiProbe(GpuProbeConfig())
    calls = _output(monkeypatch, "0, GPU-test, 100, 900, 1000\n")
    assert probe.snapshot().uuid == "GPU-test"
    assert calls[0]["timeout"] == 5.0
    calls = _output(monkeypatch, "GPU-test, 10, python, [N/A]\n")
    rows = probe.processes(gpu_uuid="GPU-test")
    assert rows[0].pid == 10 and rows[0].used_memory_mib is None
    assert calls[0]["timeout"] == 5.0


@pytest.mark.parametrize("method", ["snapshot", "processes"])
def test_query_timeout_is_not_empty_success(monkeypatch, method):
    def run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(adapters.subprocess, "run", run)
    probe = NvidiaSmiProbe(GpuProbeConfig())
    with pytest.raises(AdapterError, match="TimeoutExpired"):
        if method == "snapshot":
            probe.snapshot()
        else:
            probe.processes(gpu_uuid="GPU-test")


@pytest.mark.parametrize("output", ["GPU-test, 10, python\n", "GPU-test, bad, python, 5\n"])
def test_malformed_process_output_is_not_empty(monkeypatch, output):
    _output(monkeypatch, output)
    probe = NvidiaSmiProbe(GpuProbeConfig())
    with pytest.raises(AdapterError, match="malformed"):
        probe.processes(gpu_uuid="GPU-test")


def test_empty_process_output_is_valid(monkeypatch):
    _output(monkeypatch, "\n")
    assert NvidiaSmiProbe(GpuProbeConfig()).processes(gpu_uuid="GPU-test") == []


@pytest.mark.parametrize("output", ["0, GPU-test, -1, 900, 1000\n", "broken\n"])
def test_invalid_gpu_snapshot_rejected(monkeypatch, output):
    _output(monkeypatch, output)
    with pytest.raises(AdapterError, match="malformed"):
        NvidiaSmiProbe(GpuProbeConfig()).snapshot()


def test_wait_budget_caps_subprocess_timeout(monkeypatch):
    calls = _output(monkeypatch, "0, GPU-test, 100, 900, 1000\n")
    probe = NvidiaSmiProbe(GpuProbeConfig(free_timeout_seconds=0.5, stable_samples=1))
    assert probe.wait_free().uuid == "GPU-test"
    assert 0 < calls[0]["timeout"] <= 0.5


def test_baseline_rejects_changed_gpu_identity(monkeypatch):
    _output(monkeypatch, "0, GPU-other, 100, 900, 1000\n")
    probe = NvidiaSmiProbe(GpuProbeConfig(stable_samples=1))
    with pytest.raises(AdapterError, match="identity changed"):
        probe.wait_for_baseline(
            baseline=GpuSnapshot(0, "GPU-test", 100, 900, 1000),
            baseline_pids=set(),
            tolerance_mib=0,
        )


def test_invalid_free_deadline_fails_before_query(monkeypatch):
    calls = _output(monkeypatch, "")
    probe = NvidiaSmiProbe(GpuProbeConfig(free_timeout_seconds=float("inf")))
    with pytest.raises(AdapterError, match="finite"):
        probe.wait_free()
    assert not calls


@pytest.mark.skipif(os.name != "posix", reason="POSIX subprocess reaping")
def test_real_hung_probe_is_reaped(tmp_path, monkeypatch):
    marker = tmp_path / "pid.txt"
    executable = tmp_path / "nvidia-smi"
    executable.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$$" > "$LOTO_TEST_PROBE_PID"\nexec sleep 30\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("LOTO_TEST_PROBE_PID", str(marker))
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    probe = NvidiaSmiProbe(GpuProbeConfig(free_timeout_seconds=2, stable_samples=1))
    started = time.monotonic()
    with pytest.raises(AdapterError, match="TimeoutExpired"):
        probe.wait_free()
    assert time.monotonic() - started < 5
    pid = int(marker.read_text(encoding="utf-8"))
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


def test_expired_deadline_never_spawns(monkeypatch):
    calls = _output(monkeypatch, "")
    probe = NvidiaSmiProbe(GpuProbeConfig())
    with pytest.raises(AdapterError, match="deadline elapsed"):
        probe.snapshot(deadline=time.monotonic() - 1)
    assert not calls


def test_nonfinite_deadline_never_spawns(monkeypatch):
    calls = _output(monkeypatch, "")
    probe = NvidiaSmiProbe(GpuProbeConfig())
    with pytest.raises(AdapterError, match="finite"):
        probe.snapshot(deadline=float("nan"))
    assert not calls
