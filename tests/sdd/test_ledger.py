"""T-1401 (RED): contract tests for scripts/sdd/ledger.py (spec 014, G-5).

Schema: specs/005-latest-research-integration/pm/ledger-schema.md.
Implementer (T-1404) must not edit this file.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sdd" / "ledger.py"

SHA40 = "0123456789abcdef0123456789abcdef01234567"
SHA64 = "ab" * 32


@pytest.fixture()
def ledger() -> ModuleType:
    assert SCRIPT.is_file(), f"ledger module missing: {SCRIPT}"
    spec = importlib.util.spec_from_file_location("sdd_ledger_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered so dataclasses and pickling inside the module work.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _green(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "schema_version": 1,
        "run_id": "20261223T101500Z-T0603-a1b2c3",
        "ts_utc": "2026-12-23T10:15:00Z",
        "spec": "006-chronos3-provider",
        "task_id": "T-0603",
        "kind": "green_attempt",
        "actor": "local-llm:qwen3-coder-30b-a3b",
        "base_sha": SHA40,
        "head_sha": SHA40,
        "command": "uv run pytest -q tests/scripts/test_run_chronos_3_provider.py",
        "exit_code": 0,
        "status": "EXECUTED",
        "test_hash_ok": True,
        "changed_paths": ["scripts/run_chronos_3_provider.py"],
        "repairs": 1,
        "first_try_pass": False,
        "evidence_sha256": SHA64,
    }
    entry.update(overrides)
    return entry


def _review(**overrides: Any) -> dict[str, Any]:
    entry = _green(
        run_id="20261223T120000Z-T0603-d4e5f6",
        kind="review",
        actor="claude-reviewer",
        implementer="local-llm:qwen3-coder-30b-a3b",
        status="VERIFIED",
    )
    for key in ("repairs", "first_try_pass"):
        entry.pop(key)
    entry.update(overrides)
    return entry


def test_valid_green_attempt(ledger: ModuleType) -> None:
    assert ledger.validate_line(_green()) == []


def test_valid_review(ledger: ModuleType) -> None:
    assert ledger.validate_line(_review()) == []


@pytest.mark.parametrize(
    "field",
    [
        "schema_version",
        "run_id",
        "ts_utc",
        "spec",
        "task_id",
        "kind",
        "actor",
        "base_sha",
        "head_sha",
        "command",
        "exit_code",
        "status",
        "evidence_sha256",
    ],
)
def test_missing_required_field(ledger: ModuleType, field: str) -> None:
    entry = _green()
    entry.pop(field)
    errors = ledger.validate_line(entry)
    assert errors and any(field in error for error in errors)


@pytest.mark.parametrize(
    "overrides",
    [
        {"schema_version": 2},
        {"run_id": "run-1"},
        {"ts_utc": "yesterday"},
        {"task_id": "T603"},
        {"kind": "deploy"},
        {"base_sha": "abc"},
        {"head_sha": SHA40.upper()},
        {"command": ""},
        {"exit_code": "0"},
        {"exit_code": True},
        {"status": "DONE"},
        {"evidence_sha256": "ab"},
        {"repairs": 6},
        {"repairs": -1},
        {"first_try_pass": "yes"},
        {"changed_paths": "scripts/x.py"},
        {"unexpected_field": 1},
    ],
)
def test_invalid_values_rejected(ledger: ModuleType, overrides: dict[str, Any]) -> None:
    assert ledger.validate_line(_green(**overrides)) != []


def test_green_attempt_requires_task_metrics(ledger: ModuleType) -> None:
    for field in ("test_hash_ok", "changed_paths", "repairs", "first_try_pass"):
        entry = _green()
        entry.pop(field)
        assert ledger.validate_line(entry) != [], field


def test_review_by_the_implementer_is_rejected(ledger: ModuleType) -> None:
    entry = _review(actor="local-llm:qwen3-coder-30b-a3b")
    assert ledger.validate_line(entry) != []


def test_review_requires_implementer(ledger: ModuleType) -> None:
    entry = _review()
    entry.pop("implementer")
    assert ledger.validate_line(entry) != []


def test_judge_requires_decision(ledger: ModuleType) -> None:
    judge = _review(kind="judge", run_id="20261223T130000Z-T0608-0a0b0c", task_id="T-0608")
    assert ledger.validate_line(judge) != []
    assert ledger.validate_line({**judge, "decision": "MAYBE"}) != []
    assert ledger.validate_line({**judge, "decision": "REJECT"}) == []


def test_runtime_certification_requires_peak_vram(ledger: ModuleType) -> None:
    base = _green(kind="runtime_certification", actor="human", status="EXECUTED")
    for key in ("test_hash_ok", "changed_paths", "repairs", "first_try_pass"):
        base.pop(key)
    assert ledger.validate_line(base) != []
    assert ledger.validate_line({**base, "peak_vram_bytes": 12_000_000_000}) == []
    assert ledger.validate_line({**base, "peak_vram_bytes": -1}) != []


@pytest.mark.parametrize("value", ["/home/tajima/run.log", "C:\\Users\\x\\a.txt", "/Users/x/a"])
def test_private_paths_rejected_for_public_tier(ledger: ModuleType, value: str) -> None:
    assert ledger.validate_line(_green(note=f"log at {value}")) != []
    assert ledger.validate_line(_green(command=f"cat {value}")) != []


def test_append_writes_one_json_line_per_entry(ledger: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "evidence" / "ledger.jsonl"
    ledger.append_line(path, _green())
    ledger.append_line(path, _review())
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert [json.loads(line)["kind"] for line in lines] == ["green_attempt", "review"]
    assert ledger.read_lines(path) == [_green(), _review()]


def test_append_refuses_invalid_entry_and_keeps_file(ledger: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger.append_line(path, _green())
    before = path.read_bytes()
    with pytest.raises(ValueError):
        ledger.append_line(path, _green(status="DONE"))
    assert path.read_bytes() == before


def test_append_refuses_duplicate_run_id(ledger: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger.append_line(path, _green())
    with pytest.raises(ValueError):
        ledger.append_line(path, _green(note="rerun with same id"))


def test_check_verified_needs_independent_review(ledger: ModuleType) -> None:
    entries = [_green()]
    assert ledger.check_verified(entries, "T-0603") is False
    entries.append(_review(status="FAILED"))
    assert ledger.check_verified(entries, "T-0603") is False
    entries.append(_review(run_id="20261223T140000Z-T0603-0f0f0f"))
    assert ledger.check_verified(entries, "T-0603") is True
    assert ledger.check_verified(entries, "T-0604") is False


def test_main_validate(ledger: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger.append_line(path, _green())
    assert ledger.main(["validate", str(path)]) == 0
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(_green(run_id="bad")) + "\n")
    assert ledger.main(["validate", str(path)]) == 1


def test_main_append(ledger: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    assert ledger.main(["append", str(path), "--json", json.dumps(_green())]) == 0
    assert ledger.main(["append", str(path), "--json", json.dumps(_green(kind="x"))]) == 1
    assert len(ledger.read_lines(path)) == 1
