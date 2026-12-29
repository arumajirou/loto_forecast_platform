"""T-5023 (issue 482): each ending tries one LLM restore; a failed restore is not a success."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from loto.gpu_exclusive.models import (
    ForecastJobConfig,
    GpuProbeConfig,
    HttpRuntimeConfig,
    SupervisorConfig,
)
from loto.gpu_exclusive.supervisor import ExclusiveGpuSupervisor

_SIGTERM_CHILD = r"""
import json,sys,time
from pathlib import Path
from types import SimpleNamespace
from loto.gpu_exclusive.models import (
    ForecastJobConfig,GpuProbeConfig,HttpRuntimeConfig,SupervisorConfig)
from loto.gpu_exclusive.supervisor import ExclusiveGpuSupervisor

ready=Path(sys.argv[1]);work=Path(sys.argv[2])
class Runtime:
    def __init__(self):self.is_running,self.start_calls=True,0
    def running(self):return self.is_running
    def busy(self):return False
    def stop(self):self.is_running=False
    def start(self):self.start_calls+=1;self.is_running=True
    def wait_running(self,e):assert self.is_running is e
class Gpu:
    def wait_free(self):return SimpleNamespace(index=0,uuid="synthetic-gpu",memory_used_mib=0)
config=SupervisorConfig(
    qwen=HttpRuntimeConfig(running_url="http://127.0.0.1:1/running",running_contains="qwen",
        start_url="http://127.0.0.1:1/start",stop_url="http://127.0.0.1:1/stop",
        poll_interval_seconds=0.01),
    gpu=GpuProbeConfig(free_timeout_seconds=0.5),
    forecast=ForecastJobConfig(command=[sys.executable,"-c",
        "import pathlib,sys,time;"
        "pathlib.Path(sys.argv[1]).write_text('ready');time.sleep(30)",str(ready)],cwd=work),
    output_dir=work/"out",lock_path=work/"exclusive.lock")
supervisor=ExclusiveGpuSupervisor(config)
runtime=Runtime()
supervisor.runtime=runtime
supervisor.gpu=Gpu()
result=supervisor.run()
print(json.dumps({"start_calls":runtime.start_calls,"status":result["status"]}))
"""


class RecordingRuntime:
    def __init__(self, *, start_fails: bool = False) -> None:
        self.is_running = True
        self.start_fails = start_fails
        self.start_calls = 0

    def running(self) -> bool:
        return self.is_running

    def busy(self) -> bool:
        return False

    def stop(self) -> None:
        self.is_running = False

    def start(self) -> None:
        self.start_calls += 1
        if self.start_fails:
            raise RuntimeError("synthetic restore failure")
        self.is_running = True

    def wait_running(self, expected: bool) -> None:
        assert self.is_running is expected


class FakeGpu:
    def wait_free(self) -> SimpleNamespace:
        return SimpleNamespace(index=0, uuid="synthetic-gpu", memory_used_mib=0)


def _supervisor(
    tmp_path: Path,
    command: list[str],
    *,
    start_fails: bool = False,
    timeout_seconds: float | None = None,
) -> tuple[ExclusiveGpuSupervisor, RecordingRuntime]:
    config = SupervisorConfig(
        qwen=HttpRuntimeConfig(
            running_url="http://127.0.0.1:1/running",
            running_contains="qwen",
            start_url="http://127.0.0.1:1/start",
            stop_url="http://127.0.0.1:1/stop",
            poll_interval_seconds=0.01,
        ),
        gpu=GpuProbeConfig(free_timeout_seconds=0.5),
        forecast=ForecastJobConfig(
            command=command,
            cwd=tmp_path,
            timeout_seconds=timeout_seconds,
            terminate_grace_seconds=0.1,
        ),
        output_dir=tmp_path / "out",
        lock_path=tmp_path / "exclusive.lock",
    )
    supervisor = ExclusiveGpuSupervisor(config)
    runtime = RecordingRuntime(start_fails=start_fails)
    supervisor.runtime = runtime  # type: ignore[assignment]
    supervisor.gpu = FakeGpu()  # type: ignore[assignment]
    return supervisor, runtime


def test_success_ending_restores_exactly_once(tmp_path: Path) -> None:
    supervisor, runtime = _supervisor(tmp_path, [sys.executable, "-c", "print('forecast ok')"])
    result = supervisor.run()
    assert result["status"] == "PASS"
    assert result["forecast_exit_code"] == 0
    assert runtime.start_calls == 1


def test_forecast_failure_ending_restores_exactly_once(tmp_path: Path) -> None:
    supervisor, runtime = _supervisor(tmp_path, [sys.executable, "-c", "raise SystemExit(7)"])
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert result["forecast_exit_code"] == 7
    assert runtime.start_calls == 1


def test_timeout_ending_restores_exactly_once(tmp_path: Path) -> None:
    supervisor, runtime = _supervisor(
        tmp_path,
        [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout_seconds=0.2,
    )
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "exceeded timeout" in str(result["failure"])
    assert runtime.start_calls == 1


def test_sigterm_during_forecast_restores_exactly_once(tmp_path: Path) -> None:
    ready = tmp_path / "ready"
    proc = subprocess.Popen(
        [sys.executable, "-c", _SIGTERM_CHILD, str(ready), str(tmp_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 10.0
        while not ready.exists():
            if proc.poll() is not None:
                stdout, stderr = proc.communicate()
                pytest.fail(
                    f"supervisor child exited before the forecast started: "
                    f"rc={proc.returncode} stdout={stdout} stderr={stderr}"
                )
            if time.monotonic() > deadline:
                pytest.fail("forecast did not start within 10 s")
            time.sleep(0.02)
        proc.send_signal(signal.SIGTERM)
        try:
            stdout, stderr = proc.communicate(timeout=15.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            pytest.fail("supervisor did not exit after SIGTERM")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
    assert proc.returncode == 0, f"supervisor died from signal rc={proc.returncode}: {stderr}"
    payload = json.loads(stdout)
    assert payload["start_calls"] == 1
    assert payload["status"] != "PASS"


def test_failed_restore_is_llm_restore_failed_with_nonzero_exit(tmp_path: Path) -> None:
    supervisor, _ = _supervisor(
        tmp_path, [sys.executable, "-c", "print('forecast ok')"], start_fails=True
    )
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "LLM_RESTORE_FAILED" in str(result.get("failure"))
    assert result.get("exit_code") == 2
