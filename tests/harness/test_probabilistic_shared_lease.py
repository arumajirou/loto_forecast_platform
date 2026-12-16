import pytest

from loto.harness.resources.leases import FileResourceLeaseManager, ResourceLeaseTimeout
from loto.probabilistic import resources
from loto.probabilistic.resources import ProbabilisticResourcePolicy, ProbabilisticResourceScheduler


def test_gpu_conflicts_with_existing_harness_lease(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(resources, "GPU_LEASE_TIMEOUT_SECONDS", 0.03, raising=False)
    manager = FileResourceLeaseManager(tmp_path / "loto-harness" / "leases")
    scheduler = ProbabilisticResourceScheduler(ProbabilisticResourcePolicy())
    with manager.acquire("gpu:0"):
        with pytest.raises(ResourceLeaseTimeout):
            with scheduler.lease("gpu"):
                pytest.fail("GPU lease overlapped")
    with scheduler.lease("gpu"):
        assert (tmp_path / "loto-harness" / "leases" / "gpu_0.lock").is_file()


@pytest.mark.parametrize("kwargs", [{"outer_workers": 9}, {"max_gpu_jobs": 2}])
def test_reject_excess_capacity(kwargs):
    with pytest.raises(ValueError):
        ProbabilisticResourcePolicy(**kwargs)


def test_cpu_path_not_blocked_by_gpu(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    manager = FileResourceLeaseManager(tmp_path / "loto-harness" / "leases")
    scheduler = ProbabilisticResourceScheduler(ProbabilisticResourcePolicy())
    with manager.acquire("gpu:0"), scheduler.lease("light_cpu"):
        pass


def test_total_worker_limit_and_legacy_single_worker(monkeypatch):
    monkeypatch.setattr(resources, "GPU_LEASE_TIMEOUT_SECONDS", 0.02)
    policy = ProbabilisticResourcePolicy(outer_workers=1)
    assert policy.limit_for("heavy_cpu") == 1
    scheduler = ProbabilisticResourceScheduler(policy)
    with scheduler.lease("light_cpu"):
        with pytest.raises(TimeoutError):
            with scheduler.lease("heavy_cpu"):
                pytest.fail("worker budget exceeded")
    with scheduler.lease("heavy_cpu"):
        pass
