from __future__ import annotations

import os
import subprocess
import sys
import threading

import pytest

from loto.orchestration import process_observer as observer


def test_sampler_cpu_child_is_observed_without_gpu_queries(monkeypatch):
    if not sys.platform.startswith("linux"):
        pytest.importorskip("psutil")
    monkeypatch.setattr(
        observer,
        "_query_gpu_process_memory",
        lambda _: pytest.fail("CPU contract must not query GPU"),
    )
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"]) as child:
        sampler = observer.LiveProcessSampler(child.pid, query_gpu=False, poll_interval=0.02)
        rc = child.wait(timeout=5)
        result = sampler.finish(returncode=rc, timed_out=False)
    assert result.child_pid == child.pid
    assert result.sample_count >= 2
    assert result.peak_rss_mib is not None and result.peak_rss_mib > 0
    assert not result.gpu_attribution_available
    assert result.gpu_sample_count == 0
    assert result.returncode == 0


def test_sampler_gpu_filters_stale_pids_and_tracks_peaks(monkeypatch):
    samples = threading.Event()
    current = []

    def tree(pid):
        return [observer.ProcessTreeNode(pid, None, None)], 12.0

    def gpu(pids):
        current.append(pids)
        samples.set()
        return True, {10, 99}, {10: 40.0, 99: 900.0}

    monkeypatch.setattr(observer, "_sample_process_tree", tree)
    monkeypatch.setattr(observer, "_query_gpu_process_memory", gpu)
    sampler = observer.LiveProcessSampler(10, query_gpu=True, poll_interval=0.01)
    try:
        assert samples.wait(timeout=2)
    finally:
        result = sampler.finish(returncode=0, timed_out=False)
    assert current and all(pids == {10} for pids in current)
    assert result.gpu_pids == (10,)
    assert result.peak_gpu_memory_mib == 40.0
    assert result.gpu_peak_memory_by_pid_mib == {10: 40.0}
    assert result.gpu_attribution_available


def test_sampler_error_is_not_success(monkeypatch):
    entered = threading.Event()

    def fail(_pid):
        entered.set()
        raise RuntimeError("sample failed")

    monkeypatch.setattr(observer, "_sample_process_tree", fail)
    sampler = observer.LiveProcessSampler(10, query_gpu=False)
    assert entered.wait(timeout=2)
    with pytest.raises(RuntimeError, match="process sampling failed"):
        sampler.finish(returncode=None, timed_out=True)


def test_sampler_rejects_invalid_parameters():
    with pytest.raises(ValueError):
        observer.LiveProcessSampler(0, query_gpu=False)
    with pytest.raises(ValueError):
        observer.LiveProcessSampler(1, query_gpu=False, poll_interval=float("nan"))


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux procfs contract")
def test_procfs_fallback_includes_live_child_without_psutil(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]) as child:
        try:
            nodes, rss = observer._sample_process_tree(os.getpid())
            by_pid = {node.pid: node for node in nodes}
            assert child.pid in by_pid
            assert by_pid[child.pid].ppid == os.getpid()
            assert rss is not None and rss > 0
        finally:
            child.terminate()
            child.wait(timeout=5)
