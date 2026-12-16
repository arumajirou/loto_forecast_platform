from __future__ import annotations

import json
from pathlib import Path

import pytest

from loto.models.catalog_full import ModelEntry
from loto.orchestration import resource_aware_broad_campaign_impl as broad
from loto.orchestration.resource_scheduler import ResourceScheduler, ResourceSnapshot
from loto.orchestration.weighted_resource_scheduler import (
    WeightedResourceScheduler,
    configure_weighted_profiles,
)


@pytest.mark.parametrize("scheduler_type", [ResourceScheduler, WeightedResourceScheduler])
@pytest.mark.parametrize("free_mib,expected_slots", [(0, 0), (14336, 6)])
def test_broad_passes_reservation_capacity_to_scheduler(
    monkeypatch, tmp_path: Path, scheduler_type, free_mib: int, expected_slots: int
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    model = ModelEntry(
        model_id="nfauto-rnn",
        family="test",
        library="neuralforecast_auto",
        task="position_series",
        class_name="AutoRNN",
    )
    configure_weighted_profiles([model])
    monkeypatch.setattr(broad, "build_catalog", lambda: [model])
    monkeypatch.setattr(broad, "known_games", lambda: ("numbers4",))
    monkeypatch.setattr(
        broad,
        "collect_resource_snapshot",
        lambda: ResourceSnapshot(
            logical_cpus=32,
            available_ram_mib=65536,
            gpu_count=1,
            gpu_total_mib=(16384,),
            gpu_free_mib=(free_mib,),
        ),
    )
    monkeypatch.setattr(broad, "ResourceScheduler", scheduler_type)
    monkeypatch.setattr(broad, "_git_head", lambda: "fixture-head")
    seen = []

    def fake_process(command, *, cwd, env, timeout_seconds):
        seen.append(env.get("CUDA_VISIBLE_DEVICES"))
        return 0, "", "", False, {"tree_cleanup_complete": True}

    monkeypatch.setattr(broad, "_run_process", fake_process)
    out = tmp_path / "out"
    rc = broad.main(
        [
            "--output",
            str(out),
            "--models",
            model.model_id,
            "--games",
            "numbers4",
            "--loto3",
            "fixture-cli",
            "--gpu-slot-mib",
            "2048",
        ]
    )
    assert rc == 0
    summary = json.loads((out / "SUMMARY.json").read_text())
    plan = summary["resource_plan"]
    assert plan["gpu_reservation_slots"] == expected_slots
    assert plan["parallel_gpu_models"] == int(expected_slots > 0)
    assert plan["parallel_cpu_models"] == 8 - int(expected_slots > 0)
    result = json.loads((out / "RESULTS.jsonl").read_text())
    if expected_slots:
        assert result["status"] == "NO_RESULT_FILE"  # fake subprocess, no forecast claim
        assert result["lease"]["gpu_device_index"] == 0
        assert result["lease"]["released_at"] is not None
        assert seen == ["0"]
    else:
        assert result["status"] == "BLOCKED_GPU_RESOURCE"
        assert not seen
