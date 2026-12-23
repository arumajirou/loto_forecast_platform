"""Checks that splitting CI into parallel shards never drops a test file or a scanned file."""

from __future__ import annotations

import argparse
import importlib.util
import re
from pathlib import Path
from types import ModuleType

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def _load_gate() -> ModuleType:
    path = ROOT / ".github" / "check_pytest_failure_baseline.py"
    spec = importlib.util.spec_from_file_location("check_pytest_failure_baseline", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _job(name: str) -> dict:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    return workflow["jobs"][name]


def _run(job: dict, step_name: str) -> str:
    return next(step["run"] for step in job["steps"] if step["name"] == step_name)


def test_pytest_shards_cover_every_file_once() -> None:
    gate = _load_gate()
    job = _job("test")
    shards = job["strategy"]["matrix"]["shard"]
    count = len(shards)
    assert shards == list(range(1, count + 1))
    assert f'--shard "${{{{ matrix.shard }}}}/{count}"' in _run(
        job, "Run full pytest baseline gate"
    )
    files = gate.discover_test_files(ROOT)
    assert Path(__file__).resolve().relative_to(ROOT).as_posix() in files
    dealt = [path for index in shards for path in gate.select_shard(files, index, count)]
    assert sorted(dealt) == files


def test_secret_scan_shards_match_the_sed_step() -> None:
    job = _job("secret-scan")
    shards = job["strategy"]["matrix"]["shard"]
    match = re.search(
        r'sed -z -n "\$\{\{ matrix\.shard \}\}~(\d+)p"', _run(job, "Run secret scan baseline gate")
    )
    assert match is not None
    assert shards == list(range(1, int(match.group(1)) + 1))


def test_static_gates_run_in_an_existing_shard() -> None:
    job = _job("test")
    conditions = {step["if"] for step in job["steps"] if "matrix.shard" in step.get("if", "")}
    assert conditions == {"${{ matrix.shard == 1 }}"}
    assert 1 in job["strategy"]["matrix"]["shard"]


@pytest.mark.parametrize("value", ["0/4", "5/4", "4", "a/b", ""])
def test_invalid_shard_is_rejected(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        _load_gate().parse_shard(value)
