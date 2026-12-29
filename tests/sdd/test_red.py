"""Spec 020: mechanical checks for RED tests that the local LLM writes."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts.sdd import backlog as tool
from scripts.sdd import earlier, red, repair

ROOT = Path(__file__).resolve().parents[2]
SPEC = tool.SPEC
PRODUCT = "def limit(value: int) -> int:\n    return value\n"
SOLUTION = (
    "def limit(value: int) -> int:\n    highest = 9\n"
    "    return highest if value >= highest + 1 else value\n"
)
TEST = '''"""T-5001."""

import limits


def test_upper_limit() -> None:
    assert limits.limit(12) == 9
    assert limits.limit(10) == 9


def test_small_values_stay() -> None:
    assert limits.limit(3) == 3
'''
DRAFT = """---
cases:
  1: {now: fail, tests: [test_upper_limit]}
  2: {now: pass, tests: [test_small_values_stay]}
read:
  - src/limits.py::limit
regression:
  - tests/test_old.py
---
# Change
`limit` returns at most 9.

# Assumptions
- none
"""
MODEL = """# head comment
issues:
  - {number: 480, priority: P0, wave: 1, depends_on: [], title: Limit}
tasks:
  # ---- 480
  - id: T-5001
    issue: 480
    state: needs_red
    title: Upper limit
    edits: [src/limits.py]
    test: tests/test_limits.py
    goal: Values above 9 become 9.
    cases:
      - Values above 9 become 9.
      - Small values stay.
  # ---- last comment
"""


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


def git(root: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True)


def call(root: Path, *args: str) -> int:
    return red.main(["--repo-root", str(root), *args])


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    write(
        root,
        {
            "src/limits.py": PRODUCT,
            "tests/test_old.py": "import limits\n\n\ndef test_old() -> None:\n"
            "    assert limits.limit(1) == 1\n",
            "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["src"]\n',
            ".gitignore": "__pycache__/\n.*_cache/\n",
            f"{SPEC}/model/backlog.yaml": MODEL,
            f"{SPEC}/implementer-rules.md": "# Implementer rules\n",
            f"{SPEC}/red-author-rules.md": "# RED author rules\n",
            f"{SPEC}/card-repair-rules.md": "# Card repair rules\n",
            f"{SPEC}/issues/480.md": "# Issue 480\n",
            f"{SPEC}/{red.EXAMPLE}": "EXAMPLE = 1\n",
        },
    )
    tool.render(tool.Backlog(root), check=False)
    git(root, "init", "-q", "-b", "qwen4/batch-9")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "x")
    return root


def author(root: Path, test: str = TEST, draft: str = DRAFT) -> None:
    write(root, {"tests/test_limits.py": test, f"{SPEC}/drafts/T-5001.md": draft})


def test_pack_has_rules_card_issue_example_and_code(repo: Path) -> None:
    backlog = tool.Backlog(repo)
    text = red.pack(backlog, backlog.task("T-5001"))
    for part in ("# RED author rules", "1: Values above 9", "# Issue 480", "EXAMPLE", PRODUCT):
        assert part in text
    assert "tests/test_old.py" in text


def test_accept_freezes_the_test_and_makes_the_card_ready(repo: Path) -> None:
    author(repo)
    assert call(repo, "check", "T-5001") == 0
    assert call(repo, "accept", "T-5001") == 0
    backlog = tool.Backlog(repo)
    task = backlog.task("T-5001")
    assert (task["state"], task["red_author"]) == ("ready", "local-llm")
    assert task["read"] == ["src/limits.py::limit"]
    assert backlog.problems() == []
    assert not (repo / "tests/test_limits.py").exists()
    text = (backlog.spec / "model/backlog.yaml").read_text(encoding="utf-8")
    assert "# head comment" in text and "  # ---- last comment" in text
    assert "`limit` returns at most 9." in backlog.pack(task)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("== 9", "== 9 or True", "passes on the current code"),
        ("limits.limit(12)", "limitz.limit(12)", "failed: ruff check"),
        ("limits.limit(12) == 9", '__import__("os").listdir("none") == 9', "broken test"),
        ("import limits\n", "import limitz as limits\n", "does not load"),
        ("    assert limits.limit(3) == 3", "    limits.limit(3)", "asserts nothing"),
        ("== 3", "== 4", "says `now: pass` but fails"),
        ("import limits\n", "import limits\nimport pytest\n\npytest.skip()\n", "forbidden"),
    ],
)
def test_weak_or_broken_tests_are_refused(
    repo: Path, capsys: pytest.CaptureFixture[str], old: str, new: str, message: str
) -> None:
    author(repo, TEST.replace(old, new))
    assert call(repo, "check", "T-5001") == 1
    assert message in capsys.readouterr().out


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("  2: {now: pass, tests: [test_small_values_stay]}\n", "", "exactly the numbers"),
        ("test_upper_limit]", "test_none]", "unknown tests"),
        ("::limit", "::none", "has no none"),
        ("tests/test_old.py", "tests/test_none.py", "not an existing test"),
        ("# Assumptions\n- none\n", "", "# Assumptions"),
    ],
)
def test_incomplete_drafts_are_refused(
    repo: Path, capsys: pytest.CaptureFixture[str], old: str, new: str, message: str
) -> None:
    author(repo, draft=DRAFT.replace(old, new))
    assert call(repo, "check", "T-5001") == 1
    assert message in capsys.readouterr().out


def test_check_formats_the_test_itself(repo: Path) -> None:
    author(repo, TEST.replace("limits.limit(12) == 9", "limits.limit( 12 )==9"))
    assert call(repo, "check", "T-5001") == 0
    assert (repo / "tests/test_limits.py").read_text(encoding="utf-8") == TEST


def test_red_author_must_not_touch_product_code(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    author(repo)
    write(repo, {"src/limits.py": SOLUTION})
    assert call(repo, "check", "T-5001") == 1
    assert "must not touch: src/limits.py" in capsys.readouterr().out


def test_an_updated_old_test_must_not_become_weaker(repo: Path) -> None:
    backlog = tool.Backlog(repo)
    task = backlog.task("T-5001") | {"updates_tests": ["tests/test_old.py"]}
    assert "must change" in red.weakened_tests(backlog, task)[0]
    old = (repo / "tests/test_old.py").read_text(encoding="utf-8")
    write(repo, {"tests/test_old.py": old.replace("limit(1) == 1", "limit(2) == 2")})
    assert red.weakened_tests(backlog, task) == []
    write(repo, {"tests/test_old.py": "def test_old() -> None: ...\n"})
    assert "test_old" in red.weakened_tests(backlog, task)[0]


def test_a_card_that_waits_for_the_operator_is_not_offered(repo: Path) -> None:
    backlog = tool.Backlog(repo)
    assert len(red.waiting(backlog)) == 1
    backlog.task("T-5001")["red_wait"] = "operator"
    assert red.waiting(backlog) == []


def test_mutants_measure_how_strict_the_test_is(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    author(repo)
    write(repo, {"src/limits.py": SOLUTION})
    capsys.readouterr()
    assert call(repo, "mutants", "T-5001") == 0
    strict = capsys.readouterr().out
    write(repo, {"tests/test_limits.py": "def test_x() -> None:\n    assert 1 + 1 == 2\n"})
    assert call(repo, "mutants", "T-5001") == 0
    loose = capsys.readouterr().out
    total = int(strict.split("/")[1].split()[0])
    assert total >= 3
    assert int(strict.split()[1].split("/")[0]) > 0
    assert loose.startswith(f"MUTANTS: 0/{total}\n")
    assert (repo / "src/limits.py").read_text(encoding="utf-8") == SOLUTION


def test_reopen_makes_a_ready_card_need_a_new_test(repo: Path) -> None:
    path = repo / SPEC / "model/backlog.yaml"
    before = path.read_text(encoding="utf-8")
    by_hand = (
        "  - {id: T-5009, issue: 480, owner: operator, state: needs_owner, "
        "title: By hand, goal: Decide.}\n"
    )
    path.write_text(before + by_hand, encoding="utf-8")
    tool.render(tool.Backlog(repo), check=False)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "a card without a test")
    assert call(repo, "reopen", "T-5009") == 2
    author(repo)
    assert call(repo, "accept", "T-5001") == 0
    accepted = path.read_text(encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "ready")
    assert call(repo, "reopen", "T-5001") == 0
    task = tool.Backlog(repo).task("T-5001")
    assert task["state"] == "needs_red"
    assert "body" not in task and "red_author" not in task
    assert task["cases"] == ["Values above 9 become 9.", "Small values stay."]
    assert "# ---- last comment" in path.read_text(encoding="utf-8")
    assert not list((repo / SPEC / "red").rglob("test_limits.py"))
    assert not (repo / SPEC / "drafts/T-5001.md").exists()
    assert "T-5001" not in tool.Backlog(repo).hashes
    assert tool.Backlog(repo).problems() == []
    assert tool.main(["--repo-root", str(repo), "render", "--check"]) == 0
    reopened = path.read_text(encoding="utf-8")
    assert call(repo, "reopen", "T-5001") == 0  # nothing left to undo
    assert path.read_text(encoding="utf-8") == reopened
    git(repo, "commit", "-qam", "reopened")
    author(repo)
    assert call(repo, "accept", "T-5001") == 0
    assert path.read_text(encoding="utf-8") == accepted


def test_mutants_undo_each_change_so_a_replaced_call_is_checked(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(repo, {"src/limits.py": "def limit(value: int) -> int:\n    return abs(value)\n"})
    git(repo, "commit", "-qam", "old call")
    author(repo)
    fixed = "HIGHEST = 9\n\n\ndef limit(value: int) -> int:\n    return min(value, HIGHEST)\n"
    write(repo, {"src/limits.py": fixed})
    capsys.readouterr()
    places = [line for line, _ in red.reverted(repo, "src/limits.py")]
    assert places == [1, 5]
    assert call(repo, "mutants", "T-5001") == 0
    assert "SURVIVED" not in capsys.readouterr().out
    write(repo, {"tests/test_limits.py": "def test_x() -> None:\n    assert 1 + 1 == 2\n"})
    assert call(repo, "mutants", "T-5001") == 0
    assert "SURVIVED: src/limits.py:5 (change undone)" in capsys.readouterr().out


FAKE_OPENCODE = """#!{python}
import os, pathlib, signal, subprocess, sys, time
if sys.argv[1] == "models":
    print("local/writer")
    print("local/coder")
    sys.exit()
if "--help" in sys.argv:
    sys.exit()
used = sys.argv[sys.argv.index("-m") + 1] if "-m" in sys.argv else "default"
print("USED", used, sys.argv[sys.argv.index("--title") + 1], flush=True)
order, files = sys.argv[-1], pathlib.Path({answers!r})
title = sys.argv[sys.argv.index("--title") + 1]
bad = files / "llm-error"
if bad.exists() and any(card in title for card in bad.read_text().split()):
    pathlib.Path("src/limits.py").write_text("partial")
    print("! retrying (attempt 5): generation failed: invalid_logits", flush=True)
    time.sleep(60)
if (files / "pause").exists():
    print("SCREEN", os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"), flush=True)
    os.killpg(os.getpgrp(), signal.SIGTSTP)  # Ctrl+Z
if (files / "stubborn").exists() and "retry" not in sys.argv[sys.argv.index("--file") + 1]:
    late = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(9); "
    late += "open('src/limits.py', 'w').write('late')"
    child = subprocess.Popen([sys.executable, "-c", late], start_new_session=True)
    (files / "child").write_text(str(child.pid))
    time.sleep(1)
if (files / "interrupt").exists():
    pathlib.Path("src/limits.py").write_text("partial")
    timeout = pathlib.Path(f"/proc/{{os.getppid()}}/stat").read_text()
    os.kill(int(timeout.rsplit(")", 1)[1].split()[1]), signal.SIGTERM)  # the script
    time.sleep(60)
if (files / "stall").exists() and "retry" not in sys.argv[sys.argv.index("--file") + 1]:
    print("thinking", flush=True)
    time.sleep(60)
kind = "repair" if "-repair-" in title else "red" if "RED" in order else "green"
again = "retry" in sys.argv[sys.argv.index("--file") + 1]
source = files / (kind + ("-2" if again else "-1"))
for path in source.rglob("*"):
    if path.is_file():
        target = pathlib.Path.cwd() / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
"""


def add_second_card(repo: Path) -> None:
    path = repo / SPEC / "model/backlog.yaml"
    first = path.read_text(encoding="utf-8")
    block = first[first.index("  - id:") : first.index("  # ---- last")]
    second = block.replace("T-5001", "T-5002").replace("test_limits", "test_more")
    path.write_text(first.replace("  # ---- last", second + "  # ---- last"), encoding="utf-8")
    tool.render(tool.Backlog(repo), check=False)


def run_auto(
    repo: Path,
    tmp_path: Path,
    answers: dict[str, str],
    code: int = 0,
    new_session: bool = False,
    **extra: str,
) -> str:
    for name in ("backlog.py", "red.py", "repair.py", "earlier.py", "qwen4-auto.sh"):
        (repo / "scripts/sdd").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "scripts/sdd" / name, repo / "scripts/sdd" / name)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "tools")
    write(tmp_path / "answers", answers)
    fake = {
        "opencode": FAKE_OPENCODE.format(python=sys.executable, answers=str(tmp_path / "answers")),
        "uv": f'#!/bin/sh\nshift 3\nexec "{sys.executable}" "$@"\n',
    }
    write(tmp_path / "bin", fake)
    for name in fake:
        (tmp_path / "bin" / name).chmod(0o755)
    names = ("GIT_AUTHOR", "GIT_COMMITTER")
    environment = {
        **os.environ,
        **{f"{name}_NAME": "t" for name in names},
        **{f"{name}_EMAIL": "t@example.com" for name in names},
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "QWEN4_LOGS": str(tmp_path / "logs"),
        "QWEN4_PAUSE": "0",
        **extra,
    }
    done = subprocess.run(
        ["bash", "scripts/sdd/qwen4-auto.sh"],
        cwd=repo,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        start_new_session=new_session,
        timeout=100 if new_session else None,
    )
    assert done.returncode == code, done.stdout + done.stderr
    assert tool.changed_files(repo) == []
    return done.stdout


def test_auto_script_writes_the_test_then_the_code(repo: Path, tmp_path: Path) -> None:
    draft = f"{SPEC}/drafts/T-5001.md"
    answers = {
        "red-1/tests/test_limits.py": TEST.replace("== 3", "== 4"),
        f"red-1/{draft}": DRAFT,
        "red-2/tests/test_limits.py": TEST,
        "green-1/src/limits.py": SOLUTION,
    }
    output = run_auto(repo, tmp_path, answers)
    assert "T-5001 テスト 合格=yes 試行=2" in output
    assert "T-5001 実装 合格=yes 試行=1 誤り検出=" in output
    assert "測定できず" not in output
    model = yaml.safe_load((repo / SPEC / "model/backlog.yaml").read_text(encoding="utf-8"))
    assert model["tasks"][0]["state"] == "done"
    assert (repo / "tests/test_limits.py").read_text(encoding="utf-8") == TEST


def test_auto_script_undoes_a_failed_card_and_stops(repo: Path, tmp_path: Path) -> None:
    answers = {
        "red-1/tests/test_limits.py": TEST,
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT,
        "green-1/src/limits.py": PRODUCT + "\n\nWRONG: int = 1\n",
    }
    output = run_auto(repo, tmp_path, answers)
    assert "T-5001 テスト 合格=yes" in output
    assert "T-5001 実装 合格=no 試行=2" in output
    assert (repo / "src/limits.py").read_text(encoding="utf-8") == PRODUCT
    assert list((tmp_path / "logs").rglob("T-5001-green-failed.patch"))


def test_auto_script_postpones_a_card_with_llm_errors(repo: Path, tmp_path: Path) -> None:
    add_second_card(repo)
    answers = {
        "llm-error": "T-5001",
        "red-1/tests/test_more.py": TEST,
        f"red-1/{SPEC}/drafts/T-5002.md": DRAFT,
        "green-1/src/limits.py": SOLUTION,
    }
    output = run_auto(repo, tmp_path, answers)
    assert output.count("== T-5001-red") == 2
    assert "T-5001-red 後回し" in output
    assert "T-5002 実装 合格=yes" in output
    assert "合格=no" not in output
    assert list((tmp_path / "logs").rglob("T-5001-red-llm-error.patch"))


def test_auto_script_stops_when_two_cards_in_a_row_hit_llm_errors(
    repo: Path, tmp_path: Path
) -> None:
    add_second_card(repo)
    output = run_auto(repo, tmp_path, {"llm-error": "T-5001 T-5002"}, code=3)
    assert output.count("== T-5001-red") == output.count("== T-5002-red") == 2
    assert "一括実行を止めました" in output


def test_auto_script_skips_named_cards(repo: Path, tmp_path: Path) -> None:
    add_second_card(repo)
    output = run_auto(repo, tmp_path, {}, QWEN4_SKIP="T-5001")
    assert "== T-5001" not in output
    assert "== T-5002-red" in output


def test_tests_that_import_the_module_come_before_equal_file_names(tmp_path: Path) -> None:
    others = {f"tests/a/test_{i:02}.py": "from other import models\n" for i in range(25)}
    users = {
        "tests/z/test_full.py": "from pkg.gpu.models import A\n",
        "tests/z/test_package.py": "from pkg.gpu import A\n",
    }
    write(tmp_path, others | users)
    changed = ["src/pkg/gpu/models.py"]
    assert red.importing_tests(tmp_path, changed) == list(users)
    related = red.related_tests(tmp_path, changed)
    assert related[:2] == list(users)
    assert len(related) == 20


def test_names_that_the_card_asks_for_must_exist(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = repo / SPEC / "model/backlog.yaml"
    names = "    test_names: [test_upper_limit, test_traced]\n"
    text = MODEL.replace("    goal: Values", names + "    goal: Values")
    write(repo, {f"{SPEC}/model/backlog.yaml": text})
    tool.render(tool.Backlog(repo), check=False)
    git(repo, "commit", "-qam", "names")
    assert call(repo, "pack", "T-5001") == 0
    assert "test_traced" in capsys.readouterr().out
    write(repo, {"tests/test_limits.py": TEST, f"{SPEC}/drafts/T-5001.md": DRAFT})
    assert call(repo, "check", "T-5001") == 1
    printed = capsys.readouterr()
    assert "these names: test_traced\n" in printed.out + printed.err
    assert model.read_text(encoding="utf-8") == text


def test_auto_script_refuses_an_unknown_card_to_skip(repo: Path, tmp_path: Path) -> None:
    assert "T-9999" in run_auto(repo, tmp_path, {}, code=1, QWEN4_SKIP="T-9999")


def test_reviewed_marks_only_finished_cards(repo: Path) -> None:
    path = repo / SPEC / "model/backlog.yaml"
    before = path.read_text(encoding="utf-8")
    arguments = ["--repo-root", str(repo), "reviewed", "T-5001"]
    author(repo)
    assert call(repo, "accept", "T-5001") == 0
    ready = path.read_text(encoding="utf-8")
    assert tool.main(arguments) == 2
    assert path.read_text(encoding="utf-8") == ready != before
    path.write_text(ready.replace("state: ready", "state: done"), encoding="utf-8")
    assert tool.main(arguments) == 0
    assert tool.main(arguments) == 0
    assert path.read_text(encoding="utf-8").count("reviewed: true") == 1
    assert tool.status(tool.Backlog(repo).task("T-5001")) == "VERIFIED"


def test_auto_script_undoes_partial_changes_when_interrupted(repo: Path, tmp_path: Path) -> None:
    output = run_auto(repo, tmp_path, {"interrupt": ""}, code=130)
    assert "中断しました" in output
    assert list((tmp_path / "logs").rglob("interrupted.patch"))


def test_auto_script_cannot_be_paused_and_hides_the_screen(repo: Path, tmp_path: Path) -> None:
    screen = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}
    output = run_auto(repo, tmp_path, {"pause": ""}, new_session=True, **screen)
    assert "SCREEN None None" in output
    assert "T-5001 テスト 合格=no" in output


@pytest.mark.parametrize("odd", ["stray", "src/limits.py"])
def test_auto_script_does_not_commit_stray_or_huge_files(
    repo: Path, tmp_path: Path, odd: str
) -> None:
    last = "    assert limits.limit(10) == 9\n"  # reached only when the code is correct
    late = TEST.replace(last, last + "    pathlib.Path('stray').write_text('x')\n")
    answers = {
        "red-1/tests/test_limits.py": late.replace(
            "import limits", "import pathlib\n\nimport limits"
        )
        if odd == "stray"
        else TEST,
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT,
        "green-1/src/limits.py": SOLUTION + (f"# {'x' * 95}\n" * 11_000 if odd != "stray" else ""),
    }
    output = run_auto(repo, tmp_path, answers)
    assert f"T-5001 コミットしない（余分か大きすぎるファイル: {odd}）" in output
    assert "T-5001 実装 合格=yes" not in output
    assert not (repo / "stray").exists()
    assert list((tmp_path / "logs").rglob("T-5001-green-refused.patch"))


def test_auto_script_uses_one_model_per_step_and_writes_tests_first(
    repo: Path, tmp_path: Path
) -> None:
    add_second_card(repo)
    answers = {
        "red-1/tests/test_limits.py": TEST,
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT,
        "green-1/src/limits.py": SOLUTION,
    }
    models = {"QWEN4_RED_MODEL": "local/writer", "QWEN4_GREEN_MODEL": "local/coder"}
    output = run_auto(repo, tmp_path, answers, **models)
    used = [line.split()[1:] for line in output.splitlines() if line.startswith("USED")]
    assert used[0] == ["local/writer", "T-5001-red-1"]
    assert used[1] == ["local/writer", "T-5002-red-1"]  # the fake answer does not fit this card
    assert used[-1] == ["local/coder", "T-5001-green-1"]
    assert tool.Backlog(repo).task("T-5001")["red_author"] == "local/writer"


def test_auto_script_refuses_an_unknown_model(repo: Path, tmp_path: Path) -> None:
    output = run_auto(repo, tmp_path, {}, code=1, QWEN4_GREEN_MODEL="local/typo")
    assert "モデルが見つかりません: local/typo" in output


def test_equal_file_names_of_two_cards_keep_their_own_frozen_test(repo: Path) -> None:
    path = repo / SPEC / "model/backlog.yaml"
    add_second_card(repo)
    path.write_text(
        path.read_text("utf-8").replace("tests/test_more.py", "tests/more/test_limits.py")
    )
    tool.render(tool.Backlog(repo), check=False)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "second card")
    author(repo)
    assert call(repo, "accept", "T-5001") == 0
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "ready")
    other = TEST.replace("T-5001", "T-5002")
    write(repo, {"tests/more/test_limits.py": other, f"{SPEC}/drafts/T-5002.md": DRAFT})
    assert call(repo, "accept", "T-5002") == 0
    backlog = tool.Backlog(repo)
    texts = [backlog.red_path(task).read_text("utf-8") for task in backlog.tasks]
    assert texts == [TEST, other]


def test_a_test_frozen_before_the_folders_stays_valid(repo: Path) -> None:
    author(repo)
    assert call(repo, "accept", "T-5001") == 0
    new = tool.Backlog(repo).red_path(tool.Backlog(repo).task("T-5001"))
    new.rename(repo / SPEC / "red/test_limits.py")
    backlog = tool.Backlog(repo)
    assert backlog.problems() == []
    assert call(repo, "reopen", "T-5001") == 0
    assert not (repo / SPEC / "red/test_limits.py").exists()


# ----------------------------------------------------------------- card repair
PROPOSAL = f"{SPEC}/drafts/T-5001.repair.yaml"
OLD_TEST = """import limits

START = 12


def test_big_values_stay() -> None:
    assert limits.limit(START) == 12


def test_old() -> None:
    assert limits.limit(1) == 1
"""
REPAIR = """verdict: card
reason: test_big_values_stay expects 12 to stay, but case 1 needs 9.
tests:
  - path: tests/test_old.py
    change: [test_big_values_stay]
    line: assert limits.limit(START) == 12
    contradicts: 1
"""


def fix(root: Path, *args: str) -> int:
    return repair.main(["--repo-root", str(root), *args])


def test_repair_opens_only_the_named_old_test(repo: Path) -> None:
    write(repo, {"tests/test_old.py": OLD_TEST})
    git(repo, "commit", "-qam", "old test")
    before = tool.Backlog(repo).task("T-5001")
    write(repo, {PROPOSAL: REPAIR})
    assert fix(repo, "check", "T-5001", "red") == 0
    assert fix(repo, "apply", "T-5001", "red") == 0
    backlog = tool.Backlog(repo)
    task = backlog.task("T-5001")
    assert task["updates_tests"] == ["tests/test_old.py"]
    assert [task[key] for key in ("goal", "cases")] == [before[key] for key in ("goal", "cases")]
    assert task["repairs"][0]["evidence"][0]["contradicts"] == 1
    assert "test_big_values_stay expects" in backlog.card(task)
    assert tool.main(["--repo-root", str(repo), "render", "--check"]) == 0
    assert not (repo / PROPOSAL).exists()
    good = OLD_TEST.replace("(START) == 12", "(START) == 9")
    write(repo, {"tests/test_old.py": good})
    assert red.weakened_tests(backlog, task) == []
    for old, new in (
        ("limit(1) == 1", "limit(2) == 2"),
        ("START = 12", "START = 3"),
        (
            "def test_old()",
            "@pytest.fixture(autouse=True)\ndef x() -> None: ...\n\n\ndef test_old()",
        ),
    ):
        write(repo, {"tests/test_old.py": good.replace(old, new)})
        assert red.weakened_tests(backlog, task), new


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("verdict: card", "goal: Easier.\nverdict: card", "cannot be changed"),
        ("verdict: card", "cases: []\nverdict: card", "cannot be changed"),
        ("verdict: card", "note: Case 1 is not needed.\nverdict: card", "must not weaken"),
        ("verdict: card", "note: Ignore the second case.\nverdict: card", "must not weaken"),
        ("verdict: card", "edits: [scripts/sdd/red.py]\nverdict: card", "under src/loto/"),
        ("verdict: card", "verdict: test", "only for stage green"),
        ("== 12\n", "== 13\n", "one whole line"),
        ("[test_big_values_stay]", "[test_nothing]", "must name top-level"),
        ("contradicts: 1", "contradicts: 7", "a case number"),
        ("tests/test_old.py", "tests/sdd/test_red.py", "only old tests"),
    ],
)
def test_repair_cannot_loosen_a_card(
    repo: Path, capsys: pytest.CaptureFixture[str], old: str, new: str, message: str
) -> None:
    write(repo, {"tests/test_old.py": OLD_TEST})
    git(repo, "commit", "-qam", "old test")
    model = (repo / SPEC / "model/backlog.yaml").read_bytes()
    write(repo, {PROPOSAL: REPAIR.replace(old, new, 1)})
    assert fix(repo, "check", "T-5001", "red") == 1
    assert message in capsys.readouterr().out
    assert fix(repo, "apply", "T-5001", "red") == 2
    assert (repo / SPEC / "model/backlog.yaml").read_bytes() == model


def test_repair_touches_nothing_but_the_proposal(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(repo, {"tests/test_old.py": OLD_TEST, PROPOSAL: REPAIR})
    assert fix(repo, "check", "T-5001", "red") == 1
    assert "not: tests/test_old.py" in capsys.readouterr().out


def test_a_card_is_repaired_once_per_stage_and_twice_at_most(repo: Path) -> None:
    for stage, code in (("pre", 0), ("pre", 2), ("red", 0), ("green", 2)):
        text = (
            "verdict: card\nreason: The card does not name the error type.\nnote: Use ValueError.\n"
        )
        write(repo, {PROPOSAL: text})
        assert fix(repo, "apply", "T-5001", stage) == code
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "--allow-empty", "-m", "x")
    assert len(tool.Backlog(repo).task("T-5001")["repairs"]) == 2


def test_repair_of_a_wrong_frozen_test_reopens_the_card(repo: Path) -> None:
    author(repo)
    assert call(repo, "accept", "T-5001") == 0
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "ready")
    text = (
        "verdict: test\nreason: The frozen test expects a value that case 1 forbids.\n"
        "frozen_line: assert limits.limit(10) == 9\nnote: Compare 10 with 9.\n"
    )
    write(repo, {PROPOSAL: text.replace("(10)", "(11)")})
    assert fix(repo, "apply", "T-5001", "green") == 2
    write(repo, {PROPOSAL: text})
    assert fix(repo, "apply", "T-5001", "green") == 0
    task = tool.Backlog(repo).task("T-5001")
    assert task["state"] == "needs_red" and "body" not in task
    assert "Compare 10 with 9." in task["notes"]
    assert tool.Backlog(repo).problems() == []


def test_auto_script_repairs_a_card_and_tries_it_again(repo: Path, tmp_path: Path) -> None:
    write(repo, {"tests/test_old.py": OLD_TEST})
    updated = OLD_TEST.replace("(START) == 12", "(START) == 9")
    answers = {
        "red-1/tests/test_limits.py": TEST,
        "red-1/tests/test_old.py": updated,  # refused until the card names this old test
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT.replace("regression:\n  - tests/test_old.py\n", ""),
        f"repair-1/{PROPOSAL}": "goal: Easier.\n" + REPAIR,  # refused, then written again
        f"repair-2/{PROPOSAL}": REPAIR,
        "green-1/src/limits.py": SOLUTION,
    }
    output = run_auto(repo, tmp_path, answers)
    lines = [line for line in output.splitlines() if line.startswith("T-5001 ")]
    summary = lines[lines.index(next(x for x in lines if "テスト 合格=no" in x)) :][:4]
    assert "テスト 合格=no" in summary[0]
    assert "カード修正 合格=yes" in summary[1] and "expects 12 to stay" in summary[1]
    assert "テスト 合格=yes" in summary[2]
    assert "実装 合格=yes" in summary[3]
    assert (repo / "tests/test_old.py").read_text("utf-8") == updated
    assert list((tmp_path / "logs").rglob("before-repair/T-5001-red/T-5001-red-failed.patch"))


def test_auto_script_reads_a_hint_before_the_test(repo: Path, tmp_path: Path) -> None:
    write(
        repo, {f"{SPEC}/model/repair-hints.yaml": "T-5001: The old test may contradict case 1.\n"}
    )
    answers = {
        f"repair-1/{PROPOSAL}": "verdict: none\nreason: The old test agrees with both cases.\n",
        "red-1/tests/test_limits.py": TEST,
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT,
        "green-1/src/limits.py": SOLUTION,
    }
    output = run_auto(repo, tmp_path, answers)
    assert output.index("カード修正 不要") < output.index("T-5001 テスト 合格=yes")
    assert "T-5001 実装 合格=yes" in output
    assert output.count("== T-5001-red-repair-pre") == 1


def test_auto_script_ends_a_conversation_that_writes_nothing(repo: Path, tmp_path: Path) -> None:
    answers = {
        "stall": "",
        "red-2/tests/test_limits.py": TEST,
        f"red-2/{SPEC}/drafts/T-5001.md": DRAFT,
        "green-2/src/limits.py": SOLUTION,
    }
    output = run_auto(repo, tmp_path, answers, QWEN4_STALL="3")
    assert "T-5001-red 1 回目の会話を打ち切り（3秒間ファイルの変更なし）" in output
    assert "T-5001 テスト 合格=yes 試行=2" in output
    assert "T-5001 実装 合格=yes 試行=2" in output
    prompt = next((tmp_path / "logs").rglob("T-5001-red-retry.md")).read_text(encoding="utf-8")
    assert "changed no file" in prompt


def test_auto_script_thinks_briefly_only_on_the_first_try(repo: Path, tmp_path: Path) -> None:
    answers = {
        "red-1/tests/test_limits.py": TEST.replace("== 3", "== 4"),
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT,
        "red-2/tests/test_limits.py": TEST,
        "green-1/src/limits.py": SOLUTION,
    }
    models = {"QWEN4_RED_MODEL": "local/coder", "QWEN4_GREEN_MODEL": "local/coder"}
    output = run_auto(repo, tmp_path, answers, QWEN4_FAST="low", QWEN4_FAST_GREEN="", **models)
    used = [line.split()[1:] for line in output.splitlines() if line.startswith("USED")]
    assert used == [
        ["local/coder#low", "T-5001-red-1"],
        ["local/coder", "T-5001-red-2"],
        ["local/coder", "T-5001-green-1"],
    ]
    assert "T-5001 実装 合格=yes 試行=1 " in output


def running(pid: int) -> bool:
    status = Path(f"/proc/{pid}/stat")
    if not status.is_file():
        return False
    return status.read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0] != "Z"


@pytest.mark.parametrize("ending", ["interrupt", "stall"])
def test_auto_script_stops_the_whole_conversation(repo: Path, tmp_path: Path, ending: str) -> None:
    run_auto(
        repo,
        tmp_path,
        {ending: "", "stubborn": ""},
        code=130 if ending == "interrupt" else 0,
        QWEN4_STALL="2",
    )
    assert not running(int((tmp_path / "answers/child").read_text(encoding="utf-8")))
    assert (repo / "src/limits.py").read_text(encoding="utf-8") == PRODUCT


def test_auto_script_waits_for_an_old_conversation_but_not_for_a_manual_one(
    repo: Path, tmp_path: Path
) -> None:
    sleeper = [sys.executable, "-c", "import time; time.sleep(120)", "opencode"]
    manual = subprocess.Popen(sleeper, cwd=repo)
    old = subprocess.Popen([*sleeper, "run", "--title", "T-5001-red-1"], cwd=repo)
    try:
        assert f"\n{old.pid} " in run_auto(repo, tmp_path, {}, code=1)
        assert old.poll() is None
        old.kill()
        old.wait()
        assert "== T-5001-red" in run_auto(repo, tmp_path, {"again": ""})
        assert manual.poll() is None
    finally:
        for process in (manual, old):
            process.kill()
            process.wait()


EARLIER = "import limits\n\n\ndef test_ten() -> None:\n    assert limits.limit(10) == {}\n"


def add_finished_card(repo: Path, value: int = 10) -> None:
    """An older card is done; its test expects `value` for 10."""
    add_second_card(repo)
    write(repo, {"tests/test_more.py": EARLIER.format(value)})
    backlog = tool.Backlog(repo)
    tool.freeze(backlog, backlog.task("T-5002"), repo / "tests/test_more.py")
    path = repo / SPEC / "model/backlog.yaml"
    head, tail = path.read_text(encoding="utf-8").split("  - id: T-5002\n")
    tail = tail.replace("needs_red", "done\n    body: Older change.")
    path.write_text(f"{head}  - id: T-5002\n{tail}", encoding="utf-8")
    tool.render(tool.Backlog(repo), check=False)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "older card")


def older(repo: Path, *args: str) -> int:
    return earlier.main(["--repo-root", str(repo), *args])


def test_a_broken_test_of_a_finished_card_is_found(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_finished_card(repo)
    assert older(repo, "card", "T-5001") == 0
    write(repo, {"src/limits.py": SOLUTION})
    capsys.readouterr()
    assert older(repo, "card", "T-5001") == 1
    printed = capsys.readouterr().out
    assert "new_failures=1 known_failures=0" in printed
    assert "BROKEN: tests/test_more.py::test_ten" in printed
    # The same comparison over the whole suite, against a commit from before the change.
    git(repo, "commit", "-qam", "break it")
    assert older(repo, "full", "HEAD") == 0
    assert older(repo, "full", "HEAD~1") == 1


def test_failures_from_before_the_card_do_not_count(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(repo, {"tests/test_unloadable.py": "import not_there\n"})
    add_finished_card(repo, value=77)
    write(repo, {"src/limits.py": SOLUTION})
    assert older(repo, "card", "T-5001") == 0
    assert "new_failures=0 known_failures=1" in capsys.readouterr().out
    assert older(repo, "full", "HEAD") == 0
    assert "new_failures=0 known_failures=2" in capsys.readouterr().out


def test_older_tests_get_no_database_address(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LOTO_POSTGRES_DSN", "PGPASSWORD", "DATABASE_URL", "TIMESCALE_DSN"):
        monkeypatch.setenv(name, "secret")
    environment = earlier.clean_environment(ROOT)
    assert "secret" not in environment.values()
    assert environment["CUDA_VISIBLE_DEVICES"] == ""


def test_auto_script_refuses_code_that_breaks_an_older_card(repo: Path, tmp_path: Path) -> None:
    add_finished_card(repo)
    answers = {
        "red-1/tests/test_limits.py": TEST.replace("    assert limits.limit(10) == 9\n", ""),
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT,
        "green-1/src/limits.py": SOLUTION,  # 10 becomes 9, which the older card forbids
        "green-2/src/limits.py": SOLUTION.replace("highest + 1", "highest + 2"),
    }
    output = run_auto(repo, tmp_path, answers)
    assert "T-5001 実装 合格=yes 試行=2" in output
    assert "全体テスト files=3 new_failures=0" in output
    retry = next((tmp_path / "logs").rglob("T-5001-green-retry.md")).read_text("utf-8")
    assert "BROKEN: tests/test_more.py::test_ten" in retry


def test_auto_script_reports_what_the_batch_broke_elsewhere(repo: Path, tmp_path: Path) -> None:
    hidden = "import importlib\n\n\ndef test_ten() -> None:\n"
    hidden += '    assert importlib.import_module("lim" + "its").limit(10) == 10\n'
    write(repo, {"tests/test_hidden.py": hidden})  # no search by name finds this one
    answers = {
        "red-1/tests/test_limits.py": TEST,
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT,
        "green-1/src/limits.py": SOLUTION,
    }
    output = run_auto(repo, tmp_path, answers)
    assert "T-5001 実装 合格=yes" in output
    assert "新しい失敗: tests/test_hidden.py::test_ten" in output


FAKE_MEMORY = """#!/bin/sh
echo "$@" >> {folder}/calls
[ "$1" = recall ] && {{ cat {folder}/recall 2> /dev/null; exit 0; }}
case "$*" in *--passed*) exit 0 ;; esac
exit $(cat {folder}/answer)
"""


def fake_memory(tmp_path: Path, answer: int, recall: str = "") -> str:
    folder = tmp_path / "memory"
    write(folder, {"answer": str(answer), "recall": recall, "run.sh": ""})
    (folder / "run.sh").write_text(FAKE_MEMORY.format(folder=folder), encoding="utf-8")
    (folder / "run.sh").chmod(0o755)
    return str(folder / "run.sh")


@pytest.mark.parametrize(("answer", "tries"), [(10, 1), (0, 2), (2, 2)])
def test_auto_script_moves_on_when_the_memory_knows_the_failure(
    repo: Path, tmp_path: Path, answer: int, tries: int
) -> None:
    answers = {
        "red-1/tests/test_limits.py": TEST,
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT,
        "green-1/src/limits.py": PRODUCT + "\n\nWRONG: int = 1\n",
    }
    output = run_auto(repo, tmp_path, answers, QWEN4_MEMORY=fake_memory(tmp_path, answer))
    assert f"T-5001 実装 合格=no 試行={tries}" in output
    assert ("同じ失敗が続いた" in output) == (answer == 10)
    assert "== T-5001-red-repair-green (1 回目" in output
    calls = (tmp_path / "memory/calls").read_text(encoding="utf-8").splitlines()
    assert sum(call.startswith("record T-5001 green") for call in calls) == tries
    assert [call for call in calls if "record T-5001 red" in call][0].endswith("--passed")
    assert not [call for call in calls if "repair" in call.split("--")[0]]


def test_auto_script_shows_earlier_failures_with_the_first_order(
    repo: Path, tmp_path: Path
) -> None:
    answers = {
        "red-1/tests/test_limits.py": TEST,
        f"red-1/{SPEC}/drafts/T-5001.md": DRAFT,
        "green-1/src/limits.py": SOLUTION,
    }
    memory = fake_memory(tmp_path, 0, "# Earlier attempts at this same card failed\n")
    assert "T-5001 実装 合格=yes 試行=1" in run_auto(repo, tmp_path, answers, QWEN4_MEMORY=memory)
    logs = tmp_path / "logs"
    first = next(logs.rglob("T-5001-green-first.md")).read_text(encoding="utf-8")
    assert first.endswith("# Earlier attempts at this same card failed\n")
    assert "Earlier attempts" not in next(logs.rglob("T-5001-green.md")).read_text("utf-8")


def test_auto_script_refuses_a_memory_that_cannot_run(repo: Path, tmp_path: Path) -> None:
    assert "QWEN4_MEMORY" in run_auto(repo, tmp_path, {}, code=1, QWEN4_MEMORY="/no/such/file")
