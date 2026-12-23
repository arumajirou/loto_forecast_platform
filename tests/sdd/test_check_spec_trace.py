"""T-1401 (RED): contract tests for scripts/sdd/check_spec_trace.py (spec 014, G-2).

The checker is the "converge" step: requirements <-> trace.csv <-> tests <-> test hashes.
Implementer (T-1403) must not edit this file.
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sdd" / "check_spec_trace.py"

REQUIREMENTS = """# 999 demo
## Requirements (EARS)
| ID | Requirement | Test |
|---|---|---|
| REQ-001 | THE demo SHALL add. | test_adds |
| REQ-002 | THE demo SHALL subtract. | test_subtracts |
Text mentioning REQ-777 outside the table is not a requirement.
"""

TEST_SOURCE = """def test_adds():
    assert 1 + 1 == 2


def test_subtracts():
    assert 2 - 1 == 1
"""


@pytest.fixture()
def checker() -> ModuleType:
    assert SCRIPT.is_file(), f"checker missing: {SCRIPT}"
    spec = importlib.util.spec_from_file_location("check_spec_trace_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered so dataclasses and pickling inside the module work.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_repo(tmp_path: Path, *, trace: str | None = None, hash_override: str | None = None):
    repo = tmp_path / "repo"
    test_file = repo / "tests" / "demo" / "test_demo.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(TEST_SOURCE, encoding="utf-8")
    spec_dir = repo / "specs" / "999-demo"
    spec_dir.mkdir(parents=True)
    (spec_dir / "requirements.md").write_text(REQUIREMENTS, encoding="utf-8")
    (spec_dir / "trace.csv").write_text(
        trace
        if trace is not None
        else "req_id,test,task\nREQ-001,test_adds,T-9903\nREQ-002,test_subtracts,T-9903\n"
        "REQ-002,existing suite,T-9908\n",
        encoding="utf-8",
    )
    digest = hash_override or _sha(test_file)
    (spec_dir / "tasks.yaml").write_text(
        "spec: 999-demo\n"
        "tasks:\n"
        "  - id: T-9901\n"
        "    owner: claude\n"
        "    status: EXECUTED\n"
        "    test_hash:\n"
        f"      tests/demo/test_demo.py: sha256:{digest}\n"
        "  - id: T-9903\n"
        "    owner: local-llm\n"
        "    status: PROPOSED\n",
        encoding="utf-8",
    )
    return repo, spec_dir, test_file


def _codes(findings) -> list[str]:
    return sorted(finding.code for finding in findings)


def test_consistent_spec_has_no_findings(checker: ModuleType, tmp_path: Path) -> None:
    repo, spec_dir, _ = _make_repo(tmp_path)
    assert checker.check_spec(spec_dir, repo) == []


def test_requirement_without_trace_row(checker: ModuleType, tmp_path: Path) -> None:
    repo, spec_dir, _ = _make_repo(tmp_path, trace="req_id,test,task\nREQ-001,test_adds,T-9903\n")
    findings = checker.check_spec(spec_dir, repo)
    assert _codes(findings) == ["REQ_WITHOUT_TEST"]
    assert "REQ-002" in findings[0].message


def test_trace_row_with_unknown_requirement(checker: ModuleType, tmp_path: Path) -> None:
    trace = (
        "req_id,test,task\nREQ-001,test_adds,T-9903\nREQ-002,test_subtracts,T-9903\n"
        "REQ-404,test_adds,T-9903\n"
    )
    repo, spec_dir, _ = _make_repo(tmp_path, trace=trace)
    findings = checker.check_spec(spec_dir, repo)
    assert _codes(findings) == ["UNKNOWN_REQ"]
    assert "REQ-404" in findings[0].message


def test_trace_names_a_test_that_does_not_exist(checker: ModuleType, tmp_path: Path) -> None:
    trace = (
        "req_id,test,task\nREQ-001,test_adds,T-9903\nREQ-002,test_subtracts,T-9903\n"
        "REQ-002,test_multiplies,T-9903\n"
    )
    repo, spec_dir, _ = _make_repo(tmp_path, trace=trace)
    findings = checker.check_spec(spec_dir, repo)
    assert _codes(findings) == ["TEST_NOT_FOUND"]
    assert "test_multiplies" in findings[0].message


def test_edited_test_file_is_a_hash_mismatch(checker: ModuleType, tmp_path: Path) -> None:
    repo, spec_dir, test_file = _make_repo(tmp_path)
    test_file.write_text(TEST_SOURCE.replace("== 2", "== 2  # weakened"), encoding="utf-8")
    findings = checker.check_spec(spec_dir, repo)
    assert _codes(findings) == ["TEST_HASH_MISMATCH"]
    assert "tests/demo/test_demo.py" in findings[0].message


def test_missing_hashed_test_file(checker: ModuleType, tmp_path: Path) -> None:
    repo, spec_dir, test_file = _make_repo(tmp_path)
    test_file.unlink()
    codes = _codes(checker.check_spec(spec_dir, repo))
    assert "TEST_FILE_MISSING" in codes


def test_non_test_rows_are_ignored(checker: ModuleType, tmp_path: Path) -> None:
    # "existing suite" in the default trace is not a pytest name and must not be reported.
    repo, spec_dir, _ = _make_repo(tmp_path)
    assert "TEST_NOT_FOUND" not in _codes(checker.check_spec(spec_dir, repo))


def test_main_exit_codes(checker: ModuleType, tmp_path: Path, capsys) -> None:
    repo, spec_dir, test_file = _make_repo(tmp_path)
    assert checker.main(["--repo-root", str(repo), str(spec_dir)]) == 0

    test_file.write_text(TEST_SOURCE + "\n", encoding="utf-8")
    assert checker.main(["--repo-root", str(repo), str(spec_dir)]) == 1
    assert "TEST_HASH_MISMATCH" in capsys.readouterr().out

    assert checker.main(["--repo-root", str(repo), str(tmp_path / "no-such-spec")]) == 2


def test_real_spec_006_is_consistent(checker: ModuleType) -> None:
    findings = checker.check_spec(ROOT / "specs" / "006-chronos3-provider", ROOT)
    assert findings == [], [f"{f.code}: {f.message}" for f in findings]
