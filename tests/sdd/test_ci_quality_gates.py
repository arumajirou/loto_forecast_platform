"""Static checks that the spec 014 CI quality gates stay wired and pinned (REQ-001, REQ-003)."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _steps() -> dict[str, str]:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    return {step["name"]: step.get("run", "") for step in workflow["jobs"]["test"]["steps"]}


def test_ci_has_quality_gate_steps() -> None:
    steps = _steps()
    secret = steps["Run secret scan baseline gate"]
    assert "detect-secrets==1.5.0" in secret and ".secrets.baseline" in secret
    audit = steps["Run dependency vulnerability baseline gate"]
    assert "pip-audit==2.10.1" in audit and ".github/pip-audit-baseline.txt" in audit
    assert "check_pip_audit_baseline.py" in audit
    mypy = steps["Run scoped mypy gate"]
    assert ".github/mypy-scope.txt" in mypy and "mypy scope path missing" in mypy


def test_quality_gates_run_before_pytest() -> None:
    names = list(_steps())
    pytest_index = names.index("Run full pytest baseline gate")
    for name in (
        "Run secret scan baseline gate",
        "Run dependency vulnerability baseline gate",
        "Run scoped mypy gate",
    ):
        assert names.index(name) < pytest_index


def test_secret_baseline_excludes_entropy_plugins_only() -> None:
    baseline = json.loads((ROOT / ".secrets.baseline").read_text("utf-8"))
    plugins = {plugin["name"] for plugin in baseline["plugins_used"]}
    assert "HexHighEntropyString" not in plugins
    assert "Base64HighEntropyString" not in plugins
    assert {"KeywordDetector", "PrivateKeyDetector", "AWSKeyDetector"} <= plugins


def test_mypy_scope_paths_exist() -> None:
    lines = (ROOT / ".github" / "mypy-scope.txt").read_text("utf-8").splitlines()
    paths = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    assert paths
    for path in paths:
        assert (ROOT / path).exists(), path
