"""T-5022 (issue 482): a busy or unknown LLM is never interrupted without --allow-interrupt."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from loto.gpu_exclusive import cli
from loto.gpu_exclusive.models import (
    ForecastJobConfig,
    GpuProbeConfig,
    HttpRuntimeConfig,
    SupervisorConfig,
)
from loto.gpu_exclusive.supervisor import ExclusiveGpuSupervisor


class _Runtime:
    """Fake LLM runtime that records stop/start calls and reports a busy state."""

    def __init__(self, busy_state: bool | None) -> None:
        self.busy_state = busy_state
        self.live = True
        self.stops = 0
        self.starts = 0

    def running(self) -> bool:
        return self.live

    def identity_snapshot(self) -> SimpleNamespace:
        return SimpleNamespace(running=self.live, body_sha256="synthetic")

    def busy(self) -> bool | None:
        return self.busy_state

    def stop(self) -> None:
        self.stops += 1
        self.live = False

    def start(self) -> None:
        self.starts += 1
        self.live = True

    def wait_running(self, expected: bool) -> None:
        assert self.live is expected


class _Gpu:
    def wait_free(self) -> SimpleNamespace:
        return SimpleNamespace(index=0, uuid="synthetic-gpu", memory_used_mib=100)


def _config(tmp_path: Path) -> SupervisorConfig:
    return SupervisorConfig(
        qwen=HttpRuntimeConfig(
            running_url="http://127.0.0.1:1/running",
            running_contains="qwen",
            start_url="http://127.0.0.1:1/start",
            stop_url="http://127.0.0.1:1/stop",
            poll_interval_seconds=0.01,
        ),
        gpu=GpuProbeConfig(free_timeout_seconds=0.1),
        forecast=ForecastJobConfig(
            command=[sys.executable, "-V"],
            cwd=tmp_path,
            timeout_seconds=5,
            terminate_grace_seconds=1,
        ),
        output_dir=tmp_path / "out",
        lock_path=tmp_path / "legacy.lock",
    )


def _make(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    busy_state: bool | None,
    allow_interrupt: bool | None = None,
) -> tuple[ExclusiveGpuSupervisor, _Runtime]:
    kwargs: dict[str, bool] = {}
    if allow_interrupt is not None:
        kwargs["allow_interrupt"] = allow_interrupt
    supervisor = ExclusiveGpuSupervisor(_config(tmp_path), **kwargs)
    runtime = _Runtime(busy_state)
    monkeypatch.setattr(supervisor, "runtime", runtime)
    monkeypatch.setattr(supervisor, "gpu", _Gpu())
    return supervisor, runtime


@pytest.mark.parametrize("busy_state", [True, None], ids=["busy", "unknown"])
def test_busy_or_unknown_runtime_gets_no_stop_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, busy_state: bool | None
) -> None:
    supervisor, runtime = _make(tmp_path, monkeypatch, busy_state)
    result = supervisor.run()
    assert runtime.stops == 0
    assert result["status"] == "FAILED"
    assert "BLOCKED_LLM_BUSY" in str(result["failure"])
    assert result["forecast_exit_code"] is None


def test_allow_interrupt_argument_overrides_busy_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervisor, runtime = _make(tmp_path, monkeypatch, True, allow_interrupt=True)
    result = supervisor.run()
    assert runtime.stops == 1
    assert runtime.starts == 1
    assert result["status"] == "PASS"


def test_config_file_cannot_enable_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload: dict[str, object] = _config(tmp_path).model_dump(mode="json")
    payload["allow_interrupt"] = True
    supervisor = ExclusiveGpuSupervisor(SupervisorConfig.model_validate(payload))
    runtime = _Runtime(True)
    monkeypatch.setattr(supervisor, "runtime", runtime)
    monkeypatch.setattr(supervisor, "gpu", _Gpu())
    result = supervisor.run()
    assert runtime.stops == 0
    assert "BLOCKED_LLM_BUSY" in str(result["failure"])


def test_cli_passes_allow_interrupt_flag_to_supervisor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bool] = []

    class _Recording:
        def __init__(self, config: SupervisorConfig, *, allow_interrupt: bool = False) -> None:
            seen.append(allow_interrupt)

        def run(self) -> dict[str, object]:
            return {"status": "PASS"}

    monkeypatch.setattr(cli, "ExclusiveGpuSupervisor", _Recording)
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(_config(tmp_path).model_dump(mode="json")), encoding="utf-8")
    assert cli.main(["--config", str(config_path), "--allow-interrupt"]) == 0
    assert seen == [True]
