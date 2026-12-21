"""Tests for .github/check_pip_audit_baseline.py (spec 014, G-1)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "check_pip_audit_baseline.py"


@pytest.fixture()
def checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_pip_audit_baseline_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered so dataclasses and pickling inside the module work.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _report(tmp_path: Path, deps: list[dict]) -> Path:
    path = tmp_path / "audit.json"
    path.write_text(json.dumps({"dependencies": deps, "fixes": []}), encoding="utf-8")
    return path


def _baseline(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "baseline.txt"
    path.write_text(text, encoding="utf-8")
    return path


def test_known_only_passes(checker: ModuleType, tmp_path: Path) -> None:
    report = _report(tmp_path, [{"name": "Pillow", "version": "1", "vulns": [{"id": "CVE-1"}]}])
    baseline = _baseline(tmp_path, "# comment\npillow CVE-1\n")
    assert checker.main(["--baseline", str(baseline), "--audit-json", str(report)]) == 0


def test_new_vulnerability_fails(checker: ModuleType, tmp_path: Path, capsys) -> None:
    report = _report(
        tmp_path,
        [{"name": "pillow", "version": "1", "vulns": [{"id": "CVE-1"}, {"id": "CVE-2"}]}],
    )
    baseline = _baseline(tmp_path, "pillow CVE-1\n")
    assert checker.main(["--baseline", str(baseline), "--audit-json", str(report)]) == 1
    assert "NEW pillow CVE-2" in capsys.readouterr().err


def test_resolved_vulnerability_is_reported_not_failed(
    checker: ModuleType, tmp_path: Path, capsys
) -> None:
    report = _report(tmp_path, [{"name": "pillow", "version": "2", "vulns": []}])
    baseline = _baseline(tmp_path, "pillow CVE-1\n")
    assert checker.main(["--baseline", str(baseline), "--audit-json", str(report)]) == 0
    assert "RESOLVED pillow CVE-1" in capsys.readouterr().out


@pytest.mark.parametrize("content", [None, "not json", "{}"])
def test_missing_or_invalid_report_fails_closed(
    checker: ModuleType, tmp_path: Path, content: str | None
) -> None:
    report = tmp_path / "audit.json"
    if content is not None:
        report.write_text(content, encoding="utf-8")
    baseline = _baseline(tmp_path, "")
    assert checker.main(["--baseline", str(baseline), "--audit-json", str(report)]) == 2


def test_package_names_are_normalised(checker: ModuleType, tmp_path: Path) -> None:
    report = _report(
        tmp_path, [{"name": "OpenTelemetry_API", "version": "1", "vulns": [{"id": "X"}]}]
    )
    baseline = _baseline(tmp_path, "opentelemetry-api X\n")
    assert checker.main(["--baseline", str(baseline), "--audit-json", str(report)]) == 0


def test_write_baseline_round_trips(checker: ModuleType, tmp_path: Path) -> None:
    report = _report(
        tmp_path, [{"name": "a", "version": "1", "vulns": [{"id": "V2"}, {"id": "V1"}]}]
    )
    baseline = tmp_path / "out.txt"
    assert (
        checker.main(["--baseline", str(baseline), "--audit-json", str(report), "--write-baseline"])
        == 0
    )
    lines = [ln for ln in baseline.read_text().splitlines() if not ln.startswith("#")]
    assert lines == ["a V1", "a V2"]
    assert checker.main(["--baseline", str(baseline), "--audit-json", str(report)]) == 0


def test_repository_baseline_is_well_formed(checker: ModuleType) -> None:
    pairs = checker.load_baseline(ROOT / ".github" / "pip-audit-baseline.txt")
    assert pairs, "baseline should list the reviewed known vulnerabilities"
