"""Spec 020: the backlog tool that hands one card at a time to the local LLM."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.sdd import backlog as tool

ROOT = Path(__file__).resolve().parents[2]
TEST_TEXT = "from answer import VALUE\n\n\ndef test_value() -> None:\n    assert VALUE == 1\n"


def ready_task(**changes: object) -> dict[str, object]:
    task: dict[str, object] = {
        "id": "T-5001",
        "issue": 480,
        "state": "ready",
        "title": "Answer",
        "creates": ["src/answer.py"],
        "edits": ["src/old.py"],
        "read": ["src/old.py:1-1"],
        "test": "tests/test_answer.py",
        "goal": "VALUE is 1.",
        "body": "# Rules\n- VALUE is 1.",
    }
    task.update(changes)
    return task


def waiting_task(**changes: object) -> dict[str, object]:
    task: dict[str, object] = {
        "id": "T-5002",
        "issue": 480,
        "state": "needs_red",
        "title": "Next",
        "depends_on": ["T-5001"],
        "edits": ["src/answer.py"],
        "test": "tests/test_next.py",
        "goal": "Later.",
        "cases": ["One case."],
    }
    task.update(changes)
    return task


def make_repo(root: Path, *tasks: dict[str, object]) -> Path:
    spec = root / tool.SPEC
    for folder in ("model", "red", "cards"):
        (spec / folder).mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir(exist_ok=True)
    (root / "src/old.py").write_text("OLD = 1\nHIDDEN = 2\n", encoding="utf-8")
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests/conftest.py").write_text(
        "import sys\nfrom pathlib import Path\n\n"
        "sys.path.insert(0, str(Path(__file__).parents[1] / 'src'))\n",
        encoding="utf-8",
    )
    (root / ".gitignore").write_text("__pycache__/\n.*_cache/\n", encoding="utf-8")
    (spec / "implementer-rules.md").write_text("# Implementer rules\n", encoding="utf-8")
    (spec / "red/test_answer.py").write_text(TEST_TEXT, encoding="utf-8")
    model = {
        "excluded_issues": {488: "owner"},
        "issues": [
            {"number": 480, "priority": "P0", "wave": 1, "depends_on": [], "title": "Answer"}
        ],
        "tasks": list(tasks) or [ready_task(), waiting_task()],
    }
    (spec / "model/backlog.yaml").write_text(yaml.safe_dump(model), encoding="utf-8")
    call(root, "freeze", "T-5001", str(spec / "red/test_answer.py"))
    git(root, "init", "-q")
    commit(root)
    return root


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def commit(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")


def call(root: Path, *args: str) -> int:
    return tool.main(["--repo-root", str(root), *args])


def test_repository_model_is_valid() -> None:
    assert tool.Backlog(ROOT).problems() == []


def test_every_child_issue_except_the_owner_decision_has_a_task() -> None:
    backlog = tool.Backlog(ROOT)
    assert {task["issue"] for task in backlog.tasks} == set(range(480, 506)) - {488}


def test_generated_files_are_current() -> None:
    assert tool.render(tool.Backlog(ROOT), check=True) == []


def test_ready_cards_fit_the_context_limit() -> None:
    backlog = tool.Backlog(ROOT)
    for task in backlog.startable():
        assert len(backlog.pack(task)) <= tool.MAX_PACK_CHARS


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"id": "T-5011"}, "id does not match"),
        ({"edits": ["src/none.py"]}, "path does not exist"),
        ({"edits": ["tests/conftest.py"]}, "forbidden path"),
        ({"edits": ["src/old.py"] * 3}, "1 to 3 files"),
        ({"depends_on": ["T-5009"]}, "unknown dependency"),
        ({"depends_on": ["T-5002"]}, "dependency cycle"),
        ({"creates": ["src/old.py"], "edits": []}, "exists already"),
        ({"body": ""}, "requires body"),
    ],
)
def test_invalid_model_is_rejected(
    tmp_path: Path, changes: dict[str, object], message: str
) -> None:
    make_repo(tmp_path, ready_task(**changes), waiting_task())
    assert message in "\n".join(tool.Backlog(tmp_path).problems())
    assert call(tmp_path, "validate") == 1


def test_changed_red_test_is_rejected(tmp_path: Path) -> None:
    make_repo(tmp_path)
    backlog = tool.Backlog(tmp_path)
    backlog.red_path(backlog.task("T-5001")).write_text("", encoding="utf-8")
    assert "RED hash mismatch" in "\n".join(tool.Backlog(tmp_path).problems())


def test_render_is_reproducible_and_removes_orphans(tmp_path: Path) -> None:
    make_repo(tmp_path)
    orphan = tmp_path / tool.SPEC / "cards/T-9999.md"
    orphan.write_text("old", encoding="utf-8")
    assert call(tmp_path, "render", "--check") == 1
    assert orphan.exists()
    assert call(tmp_path, "render") == 0
    assert not orphan.exists()
    assert call(tmp_path, "render", "--check") == 0


def test_next_offers_only_ready_cards_with_finished_dependencies(tmp_path: Path) -> None:
    second = ready_task(id="T-5002", depends_on=["T-5001"], creates=["src/b.py"])
    make_repo(tmp_path, ready_task(), second)
    assert [task["id"] for task in tool.Backlog(tmp_path).startable()] == ["T-5001"]
    (tmp_path / "src/answer.py").write_text("VALUE = 1\n", encoding="utf-8")
    make_model_done(tmp_path)
    assert [task["id"] for task in tool.Backlog(tmp_path).startable()] == ["T-5002"]


def make_model_done(root: Path) -> None:
    path = root / tool.SPEC / "model/backlog.yaml"
    model = yaml.safe_load(path.read_text(encoding="utf-8"))
    model["tasks"][0]["state"] = "done"
    path.write_text(yaml.safe_dump(model), encoding="utf-8")


def test_pack_contains_rules_card_test_and_only_the_named_lines(tmp_path: Path) -> None:
    make_repo(tmp_path)
    backlog = tool.Backlog(tmp_path)
    text = backlog.pack(backlog.task("T-5001"))
    assert "# Implementer rules" in text
    assert "VALUE is 1." in text
    assert TEST_TEXT in text
    assert "OLD = 1" in text
    assert "HIDDEN" not in text


def test_oversized_pack_is_refused(tmp_path: Path) -> None:
    make_repo(tmp_path, ready_task(body="x" * tool.MAX_PACK_CHARS))
    assert call(tmp_path, "pack", "T-5001") == 2


def test_start_copies_the_test_and_needs_a_clean_tree(tmp_path: Path) -> None:
    make_repo(tmp_path)
    assert call(tmp_path, "start", "T-5002") == 2
    assert call(tmp_path, "start", "T-5001") == 0
    assert (tmp_path / "tests/test_answer.py").read_text(encoding="utf-8") == TEST_TEXT
    assert call(tmp_path, "start", "T-5001") == 0  # nothing was written yet
    (tmp_path / "src/answer.py").write_text("VALUE = 1\n", encoding="utf-8")
    prompt = tmp_path.parent / "prompt.md"
    prompt.write_text("first prompt", encoding="utf-8")
    assert call(tmp_path, "start", "T-5001", "--output", str(prompt)) == 2
    assert prompt.read_text(encoding="utf-8") == "first prompt"


def test_check_accepts_a_correct_card(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_repo(tmp_path)
    call(tmp_path, "start", "T-5001")
    (tmp_path / "src/answer.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    capsys.readouterr()
    assert call(tmp_path, "check", "T-5001") == 0
    report = capsys.readouterr().out
    assert report.startswith("STATUS: EXECUTED\nTASK: T-5001\n")
    assert "VERIFIED" not in report


def test_check_fails_when_the_test_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_repo(tmp_path)
    call(tmp_path, "start", "T-5001")
    (tmp_path / "src/answer.py").write_text("VALUE: int = 2\n", encoding="utf-8")
    capsys.readouterr()
    assert call(tmp_path, "check", "T-5001") == 1
    assert capsys.readouterr().out.startswith("STATUS: FAILED")


@pytest.mark.parametrize(
    ("path", "text", "message"),
    [
        ("src/other.py", "X = 1\n", "outside allowed_paths"),
        ("tests/test_answer.py", "def test_value() -> None: ...\n", "frozen test was changed"),
        (None, "", "no product file was changed"),
    ],
)
def test_check_blocks_forbidden_changes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    path: str | None,
    text: str,
    message: str,
) -> None:
    make_repo(tmp_path)
    call(tmp_path, "start", "T-5001")
    if path:
        (tmp_path / "src/answer.py").write_text("VALUE: int = 1\n", encoding="utf-8")
        (tmp_path / path).write_text(text, encoding="utf-8")
    capsys.readouterr()
    assert call(tmp_path, "check", "T-5001") == 1
    report = capsys.readouterr().out
    assert report.startswith("STATUS: BLOCKED")
    assert message in report


def test_freeze_refuses_another_file_name(tmp_path: Path) -> None:
    make_repo(tmp_path)
    other = tmp_path / "test_other.py"
    other.write_text(TEST_TEXT, encoding="utf-8")
    assert call(tmp_path, "freeze", "T-5001", str(other)) == 2
