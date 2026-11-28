from __future__ import annotations

import pytest

from loto.harness.resources.leases import FileResourceLeaseManager, ResourceLeaseTimeout
from loto.orchestration.resource_scheduler_impl import (
    ResourcePolicy,
    ResourceScheduler,
    ResourceSnapshot,
    resolve_resource_plan,
)
from loto.orchestration.weighted_resource_scheduler import WeightedResourceScheduler


def test_plan_separates_job_count_from_vram_slots():
    snapshot = ResourceSnapshot(32, 65536, 1, (16303,), (15000,))
    plan = resolve_resource_plan(snapshot, gpu_slot_mib=2048)
    assert plan.parallel_gpu_models == 1
    assert plan.parallel_cpu_models == 7
    assert plan.gpu_device_slots == (6,)
    assert plan.gpu_reservation_slots == 6
    assert plan.to_dict()["gpu_reservation_slots"] == 6


def test_exclusive_job_count_is_not_reserved_slots(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    scheduler = ResourceScheduler(ResourcePolicy(max_parallel_gpu_models=6))
    lease = scheduler.acquire(requires_gpu=True, exclusive_gpu=True, lease_id="one")
    try:
        status = scheduler.gpu_resource_status()
        assert lease.slots == 6
        assert status["running_gpu_trials"] == 1
        assert status["running_gpu_trials_by_device"] == [1]
        assert status["running_gpu_reserved_slots"] == 6
        with pytest.raises(ResourceLeaseTimeout):
            scheduler.acquire(requires_gpu=True, lease_id="two", timeout=0.03)
    finally:
        scheduler.release(lease)
    assert scheduler.gpu_resource_status()["running_gpu_trials"] == 0


def test_explicit_capacity_on_second_device(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    scheduler = ResourceScheduler(
        ResourcePolicy(max_parallel_gpu_models=1, gpu_device_slots=(0, 4), gpu_reservation_slots=4)
    )
    lease = scheduler.acquire(requires_gpu=True, lease_id="one")
    try:
        assert lease.gpu_device_index == 1
        assert scheduler.gpu_resource_status()["max_parallel_gpu_models"] == 1
    finally:
        scheduler.release(lease)


def test_cpu_only_plan():
    plan = resolve_resource_plan(ResourceSnapshot(32, 65536, 1, (16303,), (1000,)))
    assert plan.parallel_gpu_models == 0
    assert plan.parallel_cpu_models == 8
    assert plan.gpu_reservation_slots == 0


def test_one_outer_worker_keeps_both_lanes():
    plan = resolve_resource_plan(
        ResourceSnapshot(32, 65536, 1, (16303,), (15000,)), outer_worker_cap=1
    )
    assert (plan.parallel_cpu_models, plan.parallel_gpu_models) == (1, 1)
    assert plan.outer_worker_cap == 1


@pytest.mark.parametrize("scheduler_type", [ResourceScheduler, WeightedResourceScheduler])
def test_gpu_disabled_cannot_have_reservations(scheduler_type):
    with pytest.raises(ValueError):
        scheduler_type(ResourcePolicy(max_parallel_gpu_models=0, gpu_reservation_slots=3))


@pytest.mark.parametrize("scheduler_type", [ResourceScheduler, WeightedResourceScheduler])
def test_scheduler_uses_shared_gpu_lease(scheduler_type, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    manager = FileResourceLeaseManager(tmp_path / "loto-harness" / "leases")
    scheduler = scheduler_type(ResourcePolicy(max_parallel_gpu_models=3))
    with manager.acquire("gpu:0"):
        with pytest.raises(ResourceLeaseTimeout):
            scheduler.acquire(requires_gpu=True, lease_id="probe", timeout=0.03)
    lease = scheduler.acquire(requires_gpu=True, lease_id="probe", timeout=1)
    try:
        with pytest.raises(ResourceLeaseTimeout):
            with manager.acquire("gpu:0", timeout_seconds=0.03):
                pass
    finally:
        scheduler.release(lease)
    with manager.acquire("gpu:0", timeout_seconds=1):
        pass
    with pytest.raises(ValueError):
        scheduler.release(lease)


@pytest.mark.parametrize("scheduler_type", [ResourceScheduler, WeightedResourceScheduler])
def test_disabled_gpu_fails_before_lock_wait(scheduler_type, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    manager = FileResourceLeaseManager(tmp_path / "loto-harness" / "leases")
    scheduler = scheduler_type(ResourcePolicy(max_parallel_gpu_models=0))
    with manager.acquire("gpu:0"):
        with pytest.raises(RuntimeError, match="GPU trial requested"):
            scheduler.acquire(requires_gpu=True, lease_id="disabled", timeout=0.03)
