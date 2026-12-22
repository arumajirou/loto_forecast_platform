"""T-1408 (RED): the spec trace checker runs in CI (spec 014, REQ-015).

Implementer (T-1405) must not edit this file.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
STEP = "Run spec trace gate"


def _steps() -> dict[str, str]:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    return {step["name"]: step.get("run", "") for step in workflow["jobs"]["test"]["steps"]}


def test_ci_runs_trace_checker_on_specs_006_and_014() -> None:
    run = _steps()[STEP]
    assert "set -Eeuo pipefail" in run
    command = " ".join(run.replace("\\\n", " ").split())
    assert (
        '"$CI_VENV/bin/python" scripts/sdd/check_spec_trace.py '
        "specs/006-chronos3-provider specs/014-quality-gates"
    ) in command


def test_trace_gate_runs_between_mypy_and_pytest() -> None:
    names = list(_steps())
    assert (
        names.index("Run scoped mypy gate")
        < names.index(STEP)
        < names.index("Run full pytest baseline gate")
    )


def test_mypy_scope_includes_sdd_scripts() -> None:
    lines = (ROOT / ".github" / "mypy-scope.txt").read_text("utf-8").splitlines()
    assert {
        ".github/check_pip_audit_baseline.py",
        "scripts/sdd/check_spec_trace.py",
        "scripts/sdd/ledger.py",
    } <= set(lines)
