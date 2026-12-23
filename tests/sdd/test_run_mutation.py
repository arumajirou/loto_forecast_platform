"""T-1500 (RED): contract tests for scripts/sdd/run_mutation.py (spec 015).

Covers REQ-002 and REQ-006..REQ-009.

mutmut itself is never started here: the command runner is injected.
Implementer (T-1501) must not edit this file.
"""

from __future__ import annotations

import configparser
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "sdd" / "run_mutation.py"
SCOPE = ROOT / ".github" / "mutation-scope.txt"

STATS: dict[str, Any] = {
    "killed": 6,
    "survived": 2,
    "total": 11,
    "no_tests": 1,
    "skipped": 1,
    "suspicious": 0,
    "timeout": 1,
    "check_was_interrupted_by_user": 0,
    "segfault": 0,
}


@pytest.fixture()
def mutation() -> ModuleType:
    assert SCRIPT.is_file(), f"mutation runner missing: {SCRIPT}"
    spec = importlib.util.spec_from_file_location("run_mutation_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered so dataclasses inside the module work.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for name, text in {
        "src/pkg/a.py": "A = 1\n",
        "src/pkg/b.py": "B = 1\n",
        "tests/test_a.py": "def test_a():\n    pass\n",
        "tests/test_b.py": "def test_b():\n    pass\n",
        "scripts/tool.py": "TOOL = 1\n",
        "pyproject.toml": "[project]\nname = 'demo'\n",
        ".github/mutation-scope.txt": "# comment\n\nsrc/pkg/a.py tests/test_a.py\n",
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


class FakeRunner:
    """Records calls; the export call writes the stats file as mutmut does."""

    def __init__(self, stats: dict[str, Any] | None = None, exit_codes: tuple[int, ...] = ()):
        self.stats = STATS if stats is None else stats
        self.exit_codes = list(exit_codes)
        self.commands: list[list[str]] = []
        self.workdirs: list[Path] = []
        self.config: dict[str, str] = {}
        self.files: set[str] = set()

    def __call__(self, command: list[str], cwd: Path) -> int:
        self.commands.append(command)
        self.workdirs.append(cwd)
        if command[-1] == "export-cicd-stats":
            (cwd / "mutants").mkdir(exist_ok=True)
            stats_file = cwd / "mutants" / "mutmut-cicd-stats.json"
            stats_file.write_text(json.dumps(self.stats), encoding="utf-8")
        else:
            parser = configparser.ConfigParser()
            parser.read(cwd / "setup.cfg", encoding="utf-8")
            self.config = dict(parser["mutmut"])
            self.files = {p.relative_to(cwd).as_posix() for p in cwd.rglob("*") if p.is_file()}
        return self.exit_codes.pop(0) if self.exit_codes else 0


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_parse_scope_reads_module_and_tests(mutation: ModuleType) -> None:
    text = (
        "# comment\n\n  src/pkg/a.py tests/test_a.py  \n"
        "src/pkg/b.py tests/test_b.py tests/test_c.py\n"
    )
    assert mutation.parse_scope(text) == [
        mutation.Target("src/pkg/a.py", ("tests/test_a.py",)),
        mutation.Target("src/pkg/b.py", ("tests/test_b.py", "tests/test_c.py")),
    ]


@pytest.mark.parametrize(
    "line",
    [
        "src/pkg/a.py",
        "scripts/tool.py tests/test_a.py",
        "src/pkg/a.txt tests/test_a.py",
        "src/pkg/a.py scripts/tool.py",
        "src/../secret.py tests/test_a.py",
    ],
)
def test_parse_scope_rejects_bad_lines(mutation: ModuleType, line: str) -> None:
    with pytest.raises(ValueError, match="line 2"):
        mutation.parse_scope(f"# comment\n{line}\n")


def test_summarize_counts_and_score(mutation: ModuleType) -> None:
    # score = (killed + timeout) / (total - skipped), rounded to 4 places
    assert mutation.summarize(STATS) == {"killed": 6, "survived": 2, "timeout": 1, "score": 0.7}
    third = {**STATS, "killed": 1, "timeout": 0, "total": 3, "skipped": 0}
    assert mutation.summarize(third)["score"] == 0.3333


def test_summarize_rejects_a_run_without_mutants(mutation: ModuleType) -> None:
    with pytest.raises(ValueError):
        mutation.summarize({**STATS, "total": 1, "skipped": 1})


def test_run_target_uses_a_temporary_copy(mutation: ModuleType, repo: Path) -> None:
    before = _snapshot(repo)
    runner = FakeRunner()
    target = mutation.Target("src/pkg/a.py", ("tests/test_a.py", "tests/test_b.py"))
    metrics = mutation.run_target(target, repo, runner, max_children=4)

    assert metrics == {"killed": 6, "survived": 2, "timeout": 1, "score": 0.7}
    assert _snapshot(repo) == before
    workdir = runner.workdirs[0]
    assert set(runner.workdirs) == {workdir}
    assert not workdir.is_relative_to(repo)
    assert not workdir.exists(), "the temporary copy must be removed after the run"
    assert {
        "src/pkg/a.py",
        "src/pkg/b.py",
        "tests/test_a.py",
        "scripts/tool.py",
        "pyproject.toml",
    } <= runner.files


def test_run_target_limits_mutation_to_the_target(mutation: ModuleType, repo: Path) -> None:
    runner = FakeRunner()
    target = mutation.Target("src/pkg/a.py", ("tests/test_a.py", "tests/test_b.py"))
    mutation.run_target(target, repo, runner, max_children=4)
    assert runner.config["source_paths"].split() == ["src"]
    assert runner.config["only_mutate"].split() == ["src/pkg/a.py"]
    selection = runner.config["pytest_add_cli_args_test_selection"].split()
    assert selection == ["tests/test_a.py", "tests/test_b.py"]
    assert runner.config["max_stack_depth"] == "8"


def test_run_target_commands_are_pinned(mutation: ModuleType, repo: Path) -> None:
    runner = FakeRunner()
    mutation.run_target(
        mutation.Target("src/pkg/a.py", ("tests/test_a.py",)), repo, runner, max_children=4
    )
    prefix = ["uv", "run", "--frozen", "--project", str(repo), "--with", "mutmut==3.10.0", "mutmut"]
    assert runner.commands == [
        [*prefix, "run", "--max-children", "4"],
        [*prefix, "export-cicd-stats"],
    ]


@pytest.mark.parametrize("exit_codes", [(1,), (0, 1)])
def test_run_target_fails_on_nonzero_exit(
    mutation: ModuleType, repo: Path, exit_codes: tuple[int, ...]
) -> None:
    runner = FakeRunner(exit_codes=exit_codes)
    with pytest.raises(RuntimeError, match="exit code 1"):
        mutation.run_target(
            mutation.Target("src/pkg/a.py", ("tests/test_a.py",)), repo, runner, max_children=4
        )
    assert len(runner.commands) == len(exit_codes)
    assert not runner.workdirs[0].exists()


def test_main_prints_one_json_line_per_module(
    mutation: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    runner = FakeRunner()
    monkeypatch.setattr(mutation, "run_command", runner)
    # Surviving mutants are a result, not an error.
    assert mutation.main(["--repo-root", str(repo)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(line) for line in lines] == [
        {
            "module": "src/pkg/a.py",
            "metrics": {"killed": 6, "survived": 2, "timeout": 1, "score": 0.7},
        }
    ]
    assert runner.commands[0][-2:] == ["--max-children", "4"]


def test_main_reports_failure(
    mutation: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setattr(mutation, "run_command", FakeRunner(exit_codes=(1,)))
    assert mutation.main(["--repo-root", str(repo)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "src/pkg/a.py" in captured.err


def test_main_rejects_more_than_eight_children(
    mutation: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = FakeRunner()
    monkeypatch.setattr(mutation, "run_command", runner)
    with pytest.raises(SystemExit) as error:
        mutation.main(["--repo-root", str(repo), "--max-children", "9"])
    assert error.value.code == 2
    assert runner.commands == []


def test_repository_scope_lists_existing_files(mutation: ModuleType) -> None:
    targets = mutation.parse_scope(SCOPE.read_text(encoding="utf-8"))
    assert (
        mutation.Target(
            "src/loto/models/providers/chronos3.py",
            ("tests/models/providers/test_chronos3_provider.py",),
        )
        in targets
    )
    for target in targets:
        for path in (target.module, *target.tests):
            assert (ROOT / path).is_file(), path
