from __future__ import annotations

import pytest

from loto.harness.resources.leases import ResourceLeaseTimeout
from loto.models.catalog_full import ModelEntry, build_catalog
from loto.orchestration.resource_scheduler import ResourcePolicy
from loto.orchestration.weighted_resource_scheduler import (
    WeightedResourceScheduler,
    configure_weighted_profiles,
)


@pytest.mark.parametrize("model,slots", [("nfauto-rnn", 1), ("nf-dlinear", 2), ("nf-timellm", 6)])
def test_weighted_slots_not_concurrency(monkeypatch, tmp_path, model, slots):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    configure_weighted_profiles(build_catalog())
    scheduler = WeightedResourceScheduler(
        ResourcePolicy(max_parallel_gpu_models=1, gpu_reservation_slots=6, gpu_device_slots=(6,))
    )
    first = scheduler.acquire(requires_gpu=True, lease_id=model)
    try:
        assert first.slots == slots
        assert first.gpu_device_index == 0
        status = scheduler.gpu_resource_status()
        assert status["running_gpu_leases"] == 1
        assert status["running_gpu_slots"] == slots
        assert status["gpu_capacity_slots"] == 6
        with pytest.raises(ResourceLeaseTimeout):
            scheduler.acquire(requires_gpu=True, lease_id="other", timeout=0.03)
    finally:
        scheduler.release(first)
    assert scheduler.gpu_resource_status()["running_gpu_leases"] == 0


def test_weighted_device_assignment(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    scheduler = WeightedResourceScheduler(
        ResourcePolicy(max_parallel_gpu_models=1, gpu_reservation_slots=4, gpu_device_slots=(0, 4))
    )
    lease = scheduler.acquire(requires_gpu=True, lease_id="unknown")
    try:
        assert lease.gpu_device_index == 1
        assert lease.to_dict()["gpu_device_index"] == 1
        assert lease.slots == 3
    finally:
        scheduler.release(lease)


def test_weighted_cpu_only_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    scheduler = WeightedResourceScheduler(ResourcePolicy(max_parallel_gpu_models=0))
    lease = scheduler.acquire(requires_gpu=False, lease_id="cpu")
    try:
        assert lease.gpu_device_index is None
        assert scheduler.gpu_capacity_slots == 0
    finally:
        scheduler.release(lease)


@pytest.mark.parametrize(
    "model_id,library,capacity",
    [("nf-dlinear", "neuralforecast", 1), ("fixture-heavy", "custom", 2)],
)
def test_insufficient_profile_capacity_fails_closed(
    monkeypatch, tmp_path, model_id, library, capacity
):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    configure_weighted_profiles(
        [
            ModelEntry(
                model_id=model_id,
                family="fixture",
                library=library,
                task="position_series",
                class_name="Fixture",
                capabilities=("gpu",),
            ),
            next(entry for entry in build_catalog() if entry.model_id == "nfauto-rnn"),
        ]
    )
    scheduler = WeightedResourceScheduler(
        ResourcePolicy(
            max_parallel_gpu_models=1,
            gpu_reservation_slots=capacity,
            gpu_device_slots=(capacity,),
        )
    )
    with pytest.raises(ValueError, match="insufficient GPU reservation capacity"):
        scheduler.acquire(requires_gpu=True, lease_id=model_id, timeout=0.3)
    light = scheduler.acquire(requires_gpu=True, lease_id="nfauto-rnn", timeout=0.3)
    try:
        assert light.slots == 1
    finally:
        scheduler.release(light)
