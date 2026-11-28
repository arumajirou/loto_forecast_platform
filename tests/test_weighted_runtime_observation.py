from __future__ import annotations

import importlib.util
import json
import os
import signal
import sys
from pathlib import Path

import pytest

from loto.orchestration import resource_aware_broad_campaign_impl as impl
from loto.orchestration.resource_scheduler import ResourcePolicy


def _load_weighted_runner_module():
    path = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "run_weighted_resource_aware_broad_campaign.py"
    )
    spec = importlib.util.spec_from_file_location("weighted_observed_runner", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_observed_scheduler_binds_real_child_pid_and_process_evidence(tmp_path) -> None:
    module = _load_weighted_runner_module()
    scheduler = module.ObservedWeightedResourceScheduler(
        ResourcePolicy(
            max_parallel_cpu_models=1,
            max_parallel_gpu_models=1,
            max_vram_mib=2048,
            timeout_seconds=5,
        )
    )
    lease = scheduler.acquire(
        requires_gpu=False,
        lease_id="sf-autoarima::numbers4",
        timeout=2,
    )
    runtime_workdir = tmp_path / "attempt" / "runtime-workdir"
    runtime_workdir.mkdir(parents=True)

    proxy = module._SubprocessProxy()
    completed = proxy.run(
        [sys.executable, "-c", "print('observed')"],
        cwd=runtime_workdir,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    scheduler.release(lease)

    assert completed.returncode == 0
    assert completed.stdout.strip() == "observed"
    assert lease.child_pid is not None
    assert lease.child_pid > 0

    evidence_path = runtime_workdir.parent / "PROCESS_OBSERVATION.json"
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert evidence["child_pid"] == lease.child_pid
    assert any(node["pid"] == lease.child_pid for node in evidence["process_tree"])
    assert evidence["sample_count"] >= 1
    assert scheduler.report()[0]["child_pid"] == lease.child_pid


def test_device_evidence_does_not_claim_fallback_without_attributed_gpu_pid() -> None:
    module = _load_weighted_runner_module()

    unresolved = module._device_evidence(
        resource_class="GPU",
        observation={"gpu_pids": [], "gpu_attribution_available": True},
    )
    attributed = module._device_evidence(
        resource_class="GPU",
        observation={"gpu_pids": [1234], "gpu_attribution_available": True},
    )
    cpu = module._device_evidence(
        resource_class="CPU",
        observation={"gpu_pids": [], "gpu_attribution_available": False},
    )

    assert unresolved["cpu_fallback_status"] == "UNRESOLVED_NO_MATCHED_GPU_PID"
    assert attributed["cpu_fallback_status"] == "NOT_OBSERVED_GPU_PID_ATTRIBUTED"
    assert cpu["cpu_fallback_status"] == "NOT_APPLICABLE_CPU_CONTRACT"


def test_weighted_cli_hooks_actual_runner_and_preserves_process_env(monkeypatch, tmp_path) -> None:
    module = _load_weighted_runner_module()
    original_scheduler = impl.ResourceScheduler
    original_classifier = impl.runtime_resource_class
    original_process = impl._run_process
    original_task = impl._run_task
    original_subprocess = impl.subprocess
    runtime_workdir = tmp_path / "runtime-workdir"
    runtime_workdir.mkdir()
    observation_path = tmp_path / "PROCESS_OBSERVATION.json"
    monkeypatch.setattr(module, "build_catalog", lambda: [])
    monkeypatch.setattr(module, "configure_weighted_profiles", lambda _: None)

    def exercise(argv):
        assert impl.ResourceScheduler is module.ObservedWeightedResourceScheduler
        assert impl.runtime_resource_class is module.weighted_runtime_resource_class
        assert impl.subprocess is original_subprocess
        assert "--gpu-slot-mib" in argv
        scheduler = impl.ResourceScheduler(
            ResourcePolicy(max_parallel_cpu_models=1, max_parallel_gpu_models=0)
        )
        lease = scheduler.acquire(requires_gpu=False, lease_id="cpu-test", timeout=2)
        try:
            env = dict(os.environ, LOTO_WEIGHTED_TEST="preserved")
            rc, stdout, _, timed_out, termination = impl._run_process(
                [
                    sys.executable,
                    "-c",
                    "import os,time; time.sleep(0.5); print(os.environ['LOTO_WEIGHTED_TEST'])",
                ],
                cwd=runtime_workdir,
                env=env,
                timeout_seconds=5,
            )
            assert rc == 0 and not timed_out
            assert stdout.strip() == "preserved"
            assert termination["tree_cleanup_complete"] is True
            assert lease.child_pid == termination["root_pid"]
            assert lease.child_pid > 0
            evidence = json.loads(observation_path.read_text(encoding="utf-8"))
            assert evidence["child_pid"] == lease.child_pid
            assert evidence["sample_count"] >= 1
            assert evidence["gpu_sample_count"] == 0
            assert evidence["returncode"] == 0
            assert not evidence["timed_out"]
            rc, _, _, timed_out, termination = impl._run_process(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                cwd=runtime_workdir,
                env=env,
                timeout_seconds=1,
            )
            assert rc is None and timed_out
            assert termination["tree_cleanup_complete"] is True
            assert lease.child_pid == termination["root_pid"]
            evidence = json.loads(observation_path.read_text(encoding="utf-8"))
            assert evidence["child_pid"] == lease.child_pid
            assert evidence["sample_count"] >= 1
            assert evidence["gpu_sample_count"] == 0
            assert evidence["timed_out"]
            assert evidence["returncode"] is None
        finally:
            scheduler.release(lease)
            del module._ACTIVE_TASK.lease
        return 0

    monkeypatch.setattr(impl, "main", exercise)
    assert module._load_base_runner() is impl
    assert module.main([]) == 0
    assert impl.ResourceScheduler is original_scheduler
    assert impl.runtime_resource_class is original_classifier
    assert impl._run_process is original_process
    assert impl._run_task is original_task

    def fail(_argv):
        assert impl.ResourceScheduler is module.ObservedWeightedResourceScheduler
        raise RuntimeError("synthetic CLI failure")

    monkeypatch.setattr(impl, "main", fail)
    with pytest.raises(RuntimeError, match="synthetic CLI failure"):
        module.main([])
    assert impl.ResourceScheduler is original_scheduler
    assert impl.runtime_resource_class is original_classifier
    assert impl._run_process is original_process
    assert impl._run_task is original_task


def test_base_spawn_hook_failure_reaps_child(tmp_path) -> None:
    children = []
    pids = []
    if os.name != "posix":
        psutil = pytest.importorskip("psutil")

    def fail(pid):
        pids.append(pid)
        if os.name != "posix":
            children.append(psutil.Process(pid))
        raise RuntimeError("spawn hook failed")

    with pytest.raises(RuntimeError, match="spawn hook failed"):
        impl._run_process(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            cwd=tmp_path,
            env=os.environ.copy(),
            timeout_seconds=5,
            on_start=fail,
        )
    assert len(pids) == 1
    if os.name == "posix":
        # waitpid raises once the child has already been reaped by the runner.
        try:
            pid, _ = os.waitpid(pids[0], os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            os.kill(pids[0], signal.SIGKILL)
            os.waitpid(pids[0], 0)
        pytest.fail("runner left an unreaped child")
    else:
        assert len(children) == 1
        assert not children[0].is_running()
