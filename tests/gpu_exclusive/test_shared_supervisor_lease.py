from __future__ import annotations

import ctypes
import os
import signal
import sys
import time
from types import SimpleNamespace

import pytest

from loto.gpu_exclusive.models import (
    ExternalGateConfig,
    ForecastJobConfig,
    GpuProbeConfig,
    HttpRuntimeConfig,
    SupervisorConfig,
)
from loto.gpu_exclusive.supervisor import ExclusiveGpuError, ExclusiveGpuSupervisor
from loto.harness.resources.leases import (
    FileResourceLeaseManager,
    GpuHandoffBlocked,
    ResourceLeaseTimeout,
)

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux GPU lease")

_CHILD = """
import os
from loto.harness.resources.admission import SharedGpuAdmission
admission = SharedGpuAdmission(
    delegated_fd=int(os.environ['LOTO_GPU_DELEGATED_FD']),
    delegated_parent_pid=int(os.environ['LOTO_GPU_DELEGATED_PARENT_PID']),
)
lease = admission.acquire(True, 1, lambda _: object())
try:
    assert os.environ['CUDA_VISIBLE_DEVICES'] == '0'
    print('delegated-child-ok')
finally:
    admission.release(lease, lambda _: None)
"""


def _make_supervisor(tmp_path, monkeypatch, command, *, shared_gpu_lease=True):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.delenv("LOTO_GPU_DELEGATED_FD", raising=False)
    monkeypatch.delenv("LOTO_GPU_DELEGATED_PARENT_PID", raising=False)
    manager = FileResourceLeaseManager(state / "loto-harness" / "leases")
    config = SupervisorConfig(
        qwen=HttpRuntimeConfig(
            running_url="http://127.0.0.1:1/running",
            running_contains="qwen",
            start_url="http://127.0.0.1:1/start",
            stop_url="http://127.0.0.1:1/stop",
            poll_interval_seconds=0.01,
        ),
        gpu=GpuProbeConfig(free_timeout_seconds=0.1),
        gate=ExternalGateConfig(
            status_url="http://127.0.0.1:1/status",
            quiesce_url="http://127.0.0.1:1/quiesce",
            close_url="http://127.0.0.1:1/close",
            open_url="http://127.0.0.1:1/open",
        ),
        forecast=ForecastJobConfig(
            command=command,
            cwd=tmp_path,
            timeout_seconds=5,
            terminate_grace_seconds=1,
        ),
        output_dir=tmp_path / "out",
        lock_path=tmp_path / "legacy.lock",
    )
    supervisor = ExclusiveGpuSupervisor(config, shared_gpu_lease=shared_gpu_lease)
    events = []

    def excluded(event):
        events.append(event)
        if shared_gpu_lease:
            with (
                pytest.raises(ResourceLeaseTimeout),
                manager.acquire("gpu:0", timeout_seconds=0.02),
            ):
                pytest.fail("common GPU lease released during handoff")
        else:
            with manager.acquire("gpu:0", timeout_seconds=0.1):
                pass

    class Runtime:
        live = True

        def running(self):
            excluded("running")
            return self.live

        def identity_snapshot(self):
            return SimpleNamespace(running=self.running(), body_sha256="test")

        def stop(self):
            excluded("stop")
            self.live = False

        def start(self):
            excluded("start")
            self.live = True

        def wait_running(self, expected):
            excluded("wait_running")
            assert self.live is expected

    class Gpu:
        def wait_free(self):
            excluded("gpu_free")
            return SimpleNamespace(index=0, uuid="synthetic-gpu", memory_used_mib=100)

        def processes(self, *, gpu_uuid):
            assert gpu_uuid == "synthetic-gpu"
            return []

    class Gate:
        state = "OPEN"

        def drain_and_close(self):
            excluded("gate_closed")
            self.state = "CLOSED"

        def open(self):
            excluded("gate_open")
            self.state = "OPEN"

        def status(self):
            excluded("gate_status")
            return {"state": self.state, "in_flight": 0}

    monkeypatch.setattr(supervisor, "runtime", Runtime())
    monkeypatch.setattr(supervisor, "gpu", Gpu())
    monkeypatch.setattr(supervisor, "gate", Gate())
    return supervisor, manager, events


def test_shared_supervisor_direct_child_and_restore(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-c", _CHILD]
    )
    result = supervisor.run()
    assert result["status"] == "PASS", result
    assert result["qwen_restored"] and result["gate_reopened"]
    assert events.index("stop") < events.index("start") < events.index("gate_open")
    stdout = supervisor.config.output_dir / "forecast.stdout.log"
    assert "delegated-child-ok" in stdout.read_text(encoding="utf-8")
    with manager.acquire("gpu:0", timeout_seconds=1):
        pass
    assert not supervisor.config.lock_path.exists()
    assert result["shared_handoff_verified"]
    assert not manager.gpu_handoff_marker.exists()


def test_shared_supervisor_contention_blocks_before_runtime(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-c", "raise SystemExit(7)"]
    )
    with manager.acquire("gpu:0", timeout_seconds=1):
        with pytest.raises(ResourceLeaseTimeout):
            supervisor.run()
    assert not events
    assert not supervisor.config.lock_path.exists()


def test_shared_supervisor_rejects_overridden_state_root(tmp_path, monkeypatch):
    supervisor, _, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    supervisor.config.forecast.env["XDG_STATE_HOME"] = str(tmp_path / "other")
    with pytest.raises(ExclusiveGpuError, match="state root"):
        supervisor.run()
    assert not events


def test_shared_supervisor_rejects_injected_delegation(tmp_path, monkeypatch):
    supervisor, _, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    supervisor.config.forecast.env["LOTO_GPU_DELEGATED_FD"] = "3"
    with pytest.raises(ExclusiveGpuError, match="externally supplied"):
        supervisor.run()
    assert not events


@pytest.mark.parametrize("timeout", [None, float("inf")])
def test_shared_supervisor_requires_timeout(tmp_path, monkeypatch, timeout):
    supervisor, _, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    supervisor.config.forecast.timeout_seconds = timeout
    with pytest.raises(ExclusiveGpuError, match="bounded forecast timeout"):
        supervisor.run()
    assert not events


def test_shared_supervisor_failed_forecast_restores_under_lease(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-c", "raise SystemExit(7)"]
    )
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert result["forecast_exit_code"] == 7
    assert result["qwen_restored"] and result["gate_reopened"]
    assert events.index("stop") < events.index("start") < events.index("gate_open")
    with manager.acquire("gpu:0", timeout_seconds=1):
        pass


def test_shared_supervisor_probe_exception_reaps_child(tmp_path, monkeypatch):
    supervisor, manager, _ = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-c", "import time; time.sleep(30)"]
    )
    running = supervisor.runtime.running
    failed = False

    def fail_probe():
        nonlocal failed
        if not failed and any(event["event"] == "forecast_started" for event in supervisor.events):
            failed = True
            raise RuntimeError("synthetic monitor failure")
        return running()

    monkeypatch.setattr(supervisor.runtime, "running", fail_probe)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "synthetic monitor failure" in result["failure"]
    assert result["qwen_restored"] and result["gate_reopened"]
    pids = [event["pid"] for event in supervisor.events if event["event"] == "forecast_started"]
    assert len(pids) == 1
    with pytest.raises(ChildProcessError):
        os.waitpid(pids[0], os.WNOHANG)
    with manager.acquire("gpu:0", timeout_seconds=1):
        pass


def test_shared_supervisor_blocks_restore_on_failed_free_check(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-c", "raise SystemExit(7)"]
    )
    wait_free = supervisor.gpu.wait_free
    calls = 0

    def fail_free():
        nonlocal calls
        calls += 1
        if calls > 1:
            raise RuntimeError("GPU still busy")
        return wait_free()

    monkeypatch.setattr(supervisor.gpu, "wait_free", fail_free)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "GPU still busy" in result["failure"]
    assert not result["qwen_restored"] and not result["gate_reopened"]
    assert "start" not in events and "gate_open" not in events
    assert not result["shared_handoff_verified"]
    assert manager.gpu_handoff_marker.is_file()
    with pytest.raises(GpuHandoffBlocked), manager.acquire("gpu:0", timeout_seconds=0.1):
        pytest.fail("unsafe handoff was admitted")


def test_shared_supervisor_uncertain_stop_does_not_reopen_gate(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])

    def fail_stop():
        raise RuntimeError("stop outcome unknown")

    monkeypatch.setattr(supervisor.runtime, "stop", fail_stop)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "LLM stop outcome is unverified" in result["failure"]
    assert not result["qwen_restored"] and not result["gate_reopened"]
    assert "gate_closed" in events and "gate_open" not in events
    assert manager.gpu_handoff_marker.is_file()


def test_shared_supervisor_timeout_reaps_child_before_restore(tmp_path, monkeypatch):
    supervisor, manager, _ = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-c", "import time; time.sleep(30)"]
    )
    supervisor.config.forecast.timeout_seconds = 0.1
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "forecast command exceeded timeout" in result["failure"]
    assert result["qwen_restored"] and result["gate_reopened"]
    pids = [event["pid"] for event in supervisor.events if event["event"] == "forecast_started"]
    assert len(pids) == 1
    with pytest.raises(ChildProcessError):
        os.waitpid(pids[0], os.WNOHANG)
    with manager.acquire("gpu:0", timeout_seconds=1):
        pass


def test_shared_supervisor_rejects_adaptive_mode(tmp_path, monkeypatch):
    supervisor, _, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    supervisor.config.residency.mode = "auto"
    with pytest.raises(ExclusiveGpuError, match="does not support adaptive residency"):
        supervisor.run()
    assert not events


def test_legacy_supervisor_does_not_delegate_or_acquire_common_lock(tmp_path, monkeypatch):
    command = (
        "import os; "
        "assert 'LOTO_GPU_DELEGATED_FD' not in os.environ; "
        "assert 'LOTO_GPU_DELEGATED_PARENT_PID' not in os.environ"
    )
    supervisor, _, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-c", command], shared_gpu_lease=False
    )
    result = supervisor.run()
    assert result["status"] == "PASS"
    assert result["qwen_restored"] and result["gate_reopened"]
    assert events.count("gpu_free") == 2


def test_shared_supervisor_blocks_on_unknown_initial_runtime(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    monkeypatch.setattr(
        supervisor.runtime,
        "identity_snapshot",
        lambda: SimpleNamespace(running=False, body_sha256=""),
    )
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "LLM runtime observation is unavailable" in result["failure"]
    assert not events
    assert manager.gpu_handoff_marker.is_file()


def test_shared_supervisor_blocks_on_residual_compute_pid(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    monkeypatch.setattr(supervisor.gpu, "processes", lambda **_: [object()])
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "GPU compute processes remain" in result["failure"]
    assert not result["qwen_restored"] and not result["gate_reopened"]
    assert "start" not in events
    assert manager.gpu_handoff_marker.is_file()


def test_shared_supervisor_requires_gate(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    monkeypatch.setattr(supervisor, "gate", None)
    with pytest.raises(ExclusiveGpuError, match="monitored request gate"):
        supervisor.run()
    assert not events
    assert not manager.gpu_handoff_marker.exists()


@pytest.mark.parametrize(
    "status",
    [
        {"state": "OPEN", "in_flight": 0},
        {"state": "CLOSED", "in_flight": 1},
        {"state": "CLOSED", "in_flight": False},
    ],
)
def test_shared_supervisor_rejects_unverified_gate_close(tmp_path, monkeypatch, status):
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    monkeypatch.setattr(supervisor.gate, "status", lambda: status)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "stop" not in events
    assert not result["gate_reopened"]
    assert manager.gpu_handoff_marker.is_file()


def test_shared_supervisor_rejects_unverified_gate_reopen(tmp_path, monkeypatch):
    supervisor, manager, _ = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    monkeypatch.setattr(supervisor.gate, "open", lambda: None)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert result["qwen_restored"]
    assert not result["gate_reopened"]
    assert not result["shared_handoff_verified"]
    assert manager.gpu_handoff_marker.is_file()


def test_shared_supervisor_gate_interruption_latches_failure(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-c", "import time; time.sleep(30)"]
    )
    original = supervisor.gate.status
    interrupted = False

    def status():
        nonlocal interrupted
        if not interrupted and any(row["event"] == "forecast_started" for row in supervisor.events):
            interrupted = True
            return {"state": "OPEN", "in_flight": 1}
        return original()

    monkeypatch.setattr(supervisor.gate, "status", status)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "gate continuity is unverified" in result["failure"]
    assert "start" not in events and "gate_open" not in events
    assert manager.gpu_handoff_marker.is_file()
    pids = [row["pid"] for row in supervisor.events if row["event"] == "forecast_started"]
    assert len(pids) == 1
    with pytest.raises(ChildProcessError):
        os.waitpid(pids[0], os.WNOHANG)


def test_shared_supervisor_rejects_gpu_uuid_change(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    original = supervisor.gpu.wait_free
    calls = 0

    def wait_free():
        nonlocal calls
        calls += 1
        snapshot = original()
        if calls == 2:
            snapshot.uuid = "different-gpu"
        return snapshot

    monkeypatch.setattr(supervisor.gpu, "wait_free", wait_free)
    monkeypatch.setattr(supervisor.gpu, "processes", lambda **_: [])
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "GPU identity changed" in result["failure"]
    assert "GPU identity continuity is unverified" in result["failure"]
    assert "start" not in events and "gate_open" not in events
    assert manager.gpu_handoff_marker.is_file()


@pytest.mark.parametrize("field", ["terminate_grace_seconds", "poll_interval_seconds"])
def test_shared_supervisor_rejects_unbounded_cleanup(tmp_path, monkeypatch, field):
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    if field == "terminate_grace_seconds":
        supervisor.config.forecast.terminate_grace_seconds = float("inf")
    else:
        supervisor.config.qwen.poll_interval_seconds = float("inf")
    with pytest.raises(ExclusiveGpuError, match="bounded cleanup and polling"):
        supervisor.run()
    assert not events
    assert not manager.gpu_handoff_marker.exists()


@pytest.fixture
def orphan_marker(tmp_path):
    # Adopt only the synthetic test orphan and restore the previous setting.
    libc = ctypes.CDLL(None, use_errno=True)
    previous = ctypes.c_int()
    assert libc.prctl(37, ctypes.byref(previous), 0, 0, 0) == 0
    assert libc.prctl(36, 1, 0, 0, 0) == 0
    marker = tmp_path / "orphan-pid.txt"
    try:
        yield marker
    finally:
        try:
            if marker.exists():
                pid = int(marker.read_text(encoding="utf-8"))
                try:
                    waited, _ = os.waitpid(pid, os.WNOHANG)
                    if waited == 0:
                        os.kill(pid, signal.SIGKILL)
                        deadline = time.monotonic() + 3
                        while time.monotonic() < deadline:
                            waited, _ = os.waitpid(pid, os.WNOHANG)
                            if waited == pid:
                                break
                            time.sleep(0.02)
                        assert waited == pid, "test orphan cleanup timed out"
                except ChildProcessError:
                    pass
        finally:
            assert libc.prctl(36, previous.value, 0, 0, 0) == 0


_GROUP_CHILD = """
import os, signal, sys, time
from pathlib import Path
marker = Path(sys.argv[1])
reader, writer = os.pipe()
pid = os.fork()
if pid == 0:
    os.close(reader)
    if sys.argv[2] == "other-group":
        os.setpgid(0, 0)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    marker.write_text(str(os.getpid()))
    os.write(writer, b'1')
    os.close(writer)
    time.sleep(30)
else:
    os.close(writer)
    assert os.read(reader, 1) == b'1'
    os.close(reader)
    if sys.argv[2] == 'timeout':
        time.sleep(30)
"""


def _assert_group_child_killed(marker):
    pid = int(marker.read_text(encoding="utf-8"))
    waited, status = os.waitpid(pid, os.WNOHANG)
    assert waited == pid
    assert os.WIFSIGNALED(status)
    assert os.WTERMSIG(status) == signal.SIGKILL


def test_shared_supervisor_cleans_orphan_and_retains_marker(tmp_path, monkeypatch, orphan_marker):
    command = [sys.executable, "-c", _GROUP_CHILD, str(orphan_marker), "exit"]
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, command)
    supervisor.config.forecast.terminate_grace_seconds = 0.2
    result = supervisor.run()
    assert result["status"] == "FAILED"
    _assert_group_child_killed(orphan_marker)
    assert "leader exited leaving live session members" in result["failure"]
    assert "start" not in events and "gate_open" not in events
    assert manager.gpu_handoff_marker.exists()


def test_shared_supervisor_timeout_cleans_stubborn_group(tmp_path, monkeypatch, orphan_marker):
    command = [sys.executable, "-c", _GROUP_CHILD, str(orphan_marker), "timeout"]
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, command)
    supervisor.config.forecast.timeout_seconds = 2
    supervisor.config.forecast.terminate_grace_seconds = 0.2
    result = supervisor.run()
    assert result["status"] == "FAILED"
    _assert_group_child_killed(orphan_marker)
    assert "forecast command exceeded timeout" in result["failure"]
    assert result["qwen_restored"] and result["gate_reopened"]
    assert events.index("start") < events.index("gate_open")
    assert not manager.gpu_handoff_marker.exists()


def test_shared_supervisor_inspection_failure_reaps_leader(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])

    def fail_scan(_):
        raise OSError("synthetic procfs failure")

    monkeypatch.setattr(supervisor, "_shared_session_members", fail_scan)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "synthetic procfs failure" in result["failure"]
    assert "start" not in events and "gate_open" not in events
    assert manager.gpu_handoff_marker.exists()
    pids = [row["pid"] for row in supervisor.events if row["event"] == "forecast_started"]
    assert len(pids) == 1
    with pytest.raises(ChildProcessError):
        os.waitpid(pids[0], os.WNOHANG)


def test_shared_supervisor_blocks_on_other_group_in_session(tmp_path, monkeypatch, orphan_marker):
    command = [sys.executable, "-c", _GROUP_CHILD, str(orphan_marker), "other-group"]
    supervisor, manager, events = _make_supervisor(tmp_path, monkeypatch, command)
    supervisor.config.forecast.terminate_grace_seconds = 0.2
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "session cleanup is unverified" in result["failure"]
    assert "start" not in events and "gate_open" not in events
    assert manager.gpu_handoff_marker.exists()
    pid = int(orphan_marker.read_text(encoding="utf-8"))
    assert os.waitpid(pid, os.WNOHANG) == (0, 0)


@pytest.mark.parametrize("shared_gpu_lease", [False, True])
def test_result_write_failure_releases_owned_legacy_lock(tmp_path, monkeypatch, shared_gpu_lease):
    supervisor, manager, _ = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-V"], shared_gpu_lease=shared_gpu_lease
    )
    target = supervisor.config.output_dir / "result.json"
    original = type(target).write_text

    def write_text(path, *args, **kwargs):
        if path == target:
            raise OSError("synthetic result write failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(type(target), "write_text", write_text)
    with pytest.raises(OSError, match="synthetic result write failure"):
        supervisor.run()
    assert not supervisor.config.lock_path.exists()
    if shared_gpu_lease:
        assert manager.gpu_handoff_marker.is_file()
        with pytest.raises(GpuHandoffBlocked), manager.acquire("gpu:0", timeout_seconds=0.1):
            pytest.fail("failed result persistence cleared marker")


@pytest.mark.parametrize("partial", [False, True])
def test_legacy_lock_write_failure_closes_owned_fd(tmp_path, monkeypatch, partial):
    supervisor, _, _ = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    written = []

    def fail_write(fd, data):
        written.append(fd)
        if partial:
            return len(data) - 1
        raise OSError("synthetic lock write failure")

    monkeypatch.setattr(os, "write", fail_write)
    try:
        with pytest.raises(OSError, match="lock"):
            supervisor._acquire_lock()
        assert len(written) == 1
        assert not supervisor.config.lock_path.exists()
        with pytest.raises(OSError):
            os.fstat(written[0])
    finally:
        for fd in written:
            try:
                os.close(fd)
            except OSError:
                pass


def test_legacy_release_preserves_replacement_lock(tmp_path, monkeypatch):
    supervisor, _, _ = _make_supervisor(tmp_path, monkeypatch, [sys.executable, "-V"])
    fd = supervisor._acquire_lock()
    path = supervisor.config.lock_path
    path.unlink()
    path.write_text("replacement owner", encoding="utf-8")
    with pytest.raises(ExclusiveGpuError, match="lock identity changed"):
        supervisor._release_lock(fd)
    assert path.read_text(encoding="utf-8") == "replacement owner"
    with pytest.raises(OSError):
        os.fstat(fd)


@pytest.mark.parametrize("shared_gpu_lease", [False, True])
def test_unverified_state_failure_retains_guard_and_closes_fd(
    tmp_path, monkeypatch, shared_gpu_lease
):
    supervisor, manager, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-V"], shared_gpu_lease=shared_gpu_lease
    )
    acquired = []
    acquire = supervisor._acquire_lock

    def acquire_lock():
        fd = acquire()
        acquired.append(fd)
        return fd

    def fail_state():
        raise OSError("synthetic state write failure")

    monkeypatch.setattr(supervisor, "_acquire_lock", acquire_lock)
    monkeypatch.setattr(supervisor, "_write_state", fail_state)
    with pytest.raises(OSError, match="synthetic state write failure"):
        supervisor.run()
    assert not events
    assert supervisor.config.lock_path.is_file()
    assert len(acquired) == 1
    with pytest.raises(OSError):
        os.fstat(acquired[0])
    if shared_gpu_lease:
        assert manager.gpu_handoff_marker.is_file()


def test_shared_supervisor_latches_runtime_reappearance(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-c", "import time; time.sleep(30)"]
    )
    original = supervisor.runtime.running
    reappeared = False

    def running():
        nonlocal reappeared
        if not reappeared and any(row["event"] == "forecast_started"
                                  for row in supervisor.events):
            reappeared = True
            return True
        return original()

    monkeypatch.setattr(supervisor.runtime, "running", running)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "LLM reappeared during GPU ownership" in result["failure"]
    assert not result["shared_handoff_verified"]
    assert "start" not in events and "gate_open" not in events
    assert manager.gpu_handoff_marker.is_file()


def test_shared_supervisor_blocks_gate_drift_during_restore(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-V"]
    )
    original = supervisor.runtime.start

    def start():
        original()
        supervisor.gate.state = "OPEN"

    monkeypatch.setattr(supervisor.runtime, "start", start)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert not result["shared_handoff_verified"]
    assert not result["gate_reopened"]
    assert "gate_open" not in events
    assert manager.gpu_handoff_marker.is_file()


def test_shared_supervisor_blocks_runtime_loss_before_gate_open(tmp_path, monkeypatch):
    supervisor, manager, events = _make_supervisor(
        tmp_path, monkeypatch, [sys.executable, "-V"]
    )
    original = supervisor.runtime.running

    def running():
        if any(row["event"] == "qwen_restored" for row in supervisor.events):
            return False
        return original()

    monkeypatch.setattr(supervisor.runtime, "running", running)
    result = supervisor.run()
    assert result["status"] == "FAILED"
    assert "runtime state changed before gate reopen" in result["failure"]
    assert not result["shared_handoff_verified"]
    assert "gate_open" not in events
    assert manager.gpu_handoff_marker.is_file()
