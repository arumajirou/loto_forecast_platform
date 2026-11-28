from dataclasses import dataclass

import pytest

from loto.harness.resources.leases import FileResourceLeaseManager, ResourceLeaseTimeout


@dataclass
class Lease:
    kind: str


def test_conflicting_gpu_lease(monkeypatch, tmp_path):
    from loto.harness.resources.admission import SharedGpuAdmission

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    root = tmp_path / "loto-harness" / "leases"
    calls = []
    admission = SharedGpuAdmission()
    with FileResourceLeaseManager(root).acquire("gpu:0"):
        with pytest.raises(ResourceLeaseTimeout):
            admission.acquire(True, 0.03, lambda t: calls.append(t))
    assert not calls
    lease = admission.acquire(True, 0.5, lambda t: Lease("gpu"))
    with pytest.raises(ResourceLeaseTimeout):
        with FileResourceLeaseManager(root).acquire("gpu:0", timeout_seconds=0.03):
            pass
    admission.release(lease, lambda value: None)
    with FileResourceLeaseManager(root).acquire("gpu:0", timeout_seconds=0.5):
        pass


def test_failed_acquire_releases_shared_lock(monkeypatch, tmp_path):
    from loto.harness.resources.admission import SharedGpuAdmission

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    admission = SharedGpuAdmission()

    def fail(_):
        raise RuntimeError("local failure")

    with pytest.raises(RuntimeError, match="local failure"):
        admission.acquire(True, 0.5, fail)
    root = tmp_path / "loto-harness" / "leases"
    with FileResourceLeaseManager(root).acquire("gpu:0", timeout_seconds=0.5):
        pass


def test_foreign_and_double_release_rejected(monkeypatch, tmp_path):
    from loto.harness.resources.admission import SharedGpuAdmission

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    a = SharedGpuAdmission()
    b = SharedGpuAdmission()
    lease = a.acquire(False, 0.5, lambda t: Lease("cpu"))
    calls = []
    with pytest.raises(ValueError):
        b.release(lease, calls.append)
    a.release(lease, calls.append)
    with pytest.raises(ValueError):
        a.release(lease, calls.append)
    assert calls == [lease]


def test_cpu_does_not_acquire_gpu(monkeypatch, tmp_path):
    from loto.harness.resources.admission import SharedGpuAdmission

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    a = SharedGpuAdmission()
    with FileResourceLeaseManager(tmp_path / "loto-harness" / "leases").acquire("gpu:0"):
        lease = a.acquire(False, 0.5, lambda t: Lease("cpu"))
        a.release(lease, lambda value: None)


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_invalid_timeout(timeout):
    from loto.harness.resources.admission import SharedGpuAdmission

    with pytest.raises(ValueError):
        SharedGpuAdmission().acquire(False, timeout, lambda t: Lease("cpu"))
