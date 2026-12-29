#!/usr/bin/env python3
"""Let the local LLM write RED tests for spec 020, and judge them mechanically.

next          list cards that need a test and whose dependencies are done
pack TASK     print the prompt for the RED author
check TASK    judge the test and the draft on the current code
accept TASK   check, freeze the test and make the card ready
reopen TASK   drop the wrong test and the draft of a ready card, so that both are written again
mutants TASK  after the card was implemented: count the small code errors that the test finds
"""

from __future__ import annotations

import argparse
import ast
import copy
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.sdd import backlog as tool  # noqa: E402
from scripts.sdd.backlog import SPEC, Backlog, BacklogError, Task, as_list  # noqa: E402

EXAMPLE = "red/test_hit_pm1_evaluation_scores.py"
FULL_FILE_CHARS = 24_000
MODEL_TEST_CHARS = 9_000
MAX_BODY_CHARS = 6_000
MAX_TEST_LINES = 200
MAX_REGRESSION = 4
MAX_MUTANTS = 12
MAX_WORKERS = 4
TEST_SECONDS = 180
FORBIDDEN_WORDS = re.compile(
    r"\b(importorskip|xfail|skipif|skip|psycopg\w*|create_engine|requests|urlopen)\b"
)
BROKEN_TEST = re.compile(r"NameError|SyntaxError|IndentationError|UnboundLocalError|FileNotFound")
SWAPS: dict[type[ast.AST], type[ast.AST]] = {
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Add,
    ast.Div: ast.Mult,
    ast.And: ast.Or,
    ast.Or: ast.And,
}
Results = dict[str, list[tuple[str, str]]]


def draft_path(task: Task) -> str:
    return f"{SPEC}/drafts/{task['id']}.md"


def waiting(backlog: Backlog) -> list[Task]:
    return [
        task
        for task in backlog.tasks
        if task["state"] == "needs_red"
        and not task.get("red_wait")
        and all(backlog.by_id[dep]["state"] == "done" for dep in as_list(task, "depends_on"))
    ]


# ------------------------------------------------------------------- pack
def outline(path: Path) -> str:
    """Signatures with line numbers, for files that are too long to paste."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    found: list[str] = []

    def visit(nodes: list[ast.stmt]) -> None:
        for node in nodes:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                found.append(f"{node.lineno}-{node.end_lineno}: {lines[node.lineno - 1]}")
                if isinstance(node, ast.ClassDef):
                    visit(node.body)

    visit(ast.parse(source).body)
    return "\n".join(found)


def importing_tests(root: Path, paths: list[str]) -> list[str]:
    """Tests that import one of the modules by its full name or through its package."""
    wanted = []
    for path in paths:
        package, _, module = (
            path.removeprefix("src/").removesuffix(".py").replace("/", ".").rpartition(".")
        )
        if package:
            wanted.append(rf"{re.escape(package)}\.{re.escape(module)}\b")
            wanted.append(rf"from {re.escape(package)} import\b")
        else:
            wanted.append(rf"^\s*(import|from) {re.escape(module)}\b")
    pattern = re.compile("|".join(wanted), re.MULTILINE)
    return [
        path.relative_to(root).as_posix()
        for path in sorted((root / "tests").rglob("test_*.py"))
        if wanted and pattern.search(path.read_text(encoding="utf-8"))
    ]


def related_tests(root: Path, paths: list[str]) -> list[str]:
    """At most 20 tests: first those that import the modules, then those that use the file names."""
    names = {Path(path).stem for path in paths} | {
        path.removeprefix("src/").removesuffix(".py").replace("/", ".") for path in paths
    }
    pattern = re.compile(r"\b(" + "|".join(re.escape(n) for n in sorted(names)) + r")\b")
    files = sorted((root / "tests").rglob("test_*.py"))
    named = [
        path.relative_to(root).as_posix()
        for path in files
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    return list(dict.fromkeys([*importing_tests(root, paths), *named]))[:20]


def model_test(root: Path, paths: list[str], nearby: list[str]) -> str:
    """The start of the old test that names the changed modules most often (fixtures, imports)."""
    names = [Path(path).stem for path in paths]
    if not nearby:
        return ""
    texts = {path: (root / path).read_text(encoding="utf-8") for path in nearby}
    best = max(nearby, key=lambda path: sum(texts[path].count(name) for name in names))
    text = texts[best]
    if len(text) > MODEL_TEST_CHARS:
        text = text[:MODEL_TEST_CHARS].rsplit("\n", 1)[0] + "\n# ... (cut)\n"
    return f"# Closest existing test: {best}\n```python\n{text}```\n"


def pack(backlog: Backlog, task: Task) -> str:
    if task not in waiting(backlog):
        raise BacklogError(f"{task['id']} takes no RED test now; see `next`")
    task_id, root = str(task["id"]), backlog.root
    card: dict[str, Any] = {
        "id": task_id,
        "title": task["title"],
        "test": task["test"],
        "draft": draft_path(task),
        "done_when": f"uv run --no-sync python scripts/sdd/red.py check {task_id}",
        "goal": task["goal"],
        "cases": dict(enumerate(map(str, task["cases"]), start=1)),
    }
    for key in ("creates", "edits", "updates_tests", "test_names", "notes", "repairs"):
        if task.get(key):
            card[key] = task[key]
    parts = [
        (backlog.spec / "red-author-rules.md").read_text(encoding="utf-8"),
        "# Card\n```yaml\n"
        + yaml.safe_dump(card, sort_keys=False, allow_unicode=True, width=1000)
        + "```\n`creates` and `edits` are the only files that the implementer may change later.\n",
        "# Issue text (background; this card covers only its goal and cases)\n"
        + (backlog.spec / f"issues/{task['issue']}.md").read_text(encoding="utf-8"),
        f"# Example of a good test\n```python\n{(backlog.spec / EXAMPLE).read_text('utf-8')}```\n",
    ]
    nearby = related_tests(root, tool.allowed_paths(task))
    if nearby:
        parts.append("# Existing tests that name these modules\n" + "\n".join(nearby) + "\n")
        parts.append(model_test(root, tool.allowed_paths(task), nearby))
    sources = as_list(task, "edits") + as_list(task, "updates_tests")
    if sources:
        parts.append("# Current code")
    for path in sources:
        text = (root / path).read_text(encoding="utf-8")
        named = any(item.startswith(f"{path}:") for item in as_list(task, "read"))
        if not named and len(text) <= FULL_FILE_CHARS or not path.endswith(".py"):
            parts.append(f"## {path}\n```\n{text}```\n")
        else:
            parts.append(
                f"## {path} (outline only; open the parts you need)\n"
                f"```\n{outline(root / path)}\n```\n"
            )
    parts += [backlog.excerpt(item) for item in as_list(task, "read")]
    return "\n".join(parts)


# ------------------------------------------------------------------ check
def read_draft(path: Path) -> tuple[dict[str, Any], str]:
    if not path.is_file():
        raise BacklogError(f"draft is missing: {path.name}")
    match = re.fullmatch(r"---\n(.*?)\n---\n(.*)", path.read_text(encoding="utf-8"), re.DOTALL)
    if not match:
        raise BacklogError("draft needs YAML front matter between two `---` lines")
    try:
        front = yaml.safe_load(match[1])
    except yaml.YAMLError as error:
        raise BacklogError(f"draft front matter is not YAML: {error}") from error
    if not isinstance(front, dict) or set(front) - {"cases", "read", "regression"}:
        raise BacklogError("draft front matter may contain only cases, read and regression")
    return front, match[2].strip()


def test_functions(source: str) -> dict[str, ast.AST]:
    return {
        node.name: node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.name.startswith("test_")
    }


def assertions(node: ast.AST) -> int:
    count = 0
    for item in ast.walk(node):
        if isinstance(item, ast.Assert):
            count += not isinstance(item.test, ast.Constant)
        elif isinstance(item, ast.Call):
            called = ast.unparse(item.func)
            count += called == "pytest.raises" or ".assert_" in called
    return count


def forbidden_words(source: str) -> set[str]:
    return {
        word
        for node in ast.walk(ast.parse(source))
        for word in [getattr(node, "attr", None), getattr(node, "id", None)]
        + [getattr(node, "module", None)]
        + [alias.name for alias in getattr(node, "names", []) if isinstance(alias, ast.alias)]
        if isinstance(word, str) and FORBIDDEN_WORDS.search(word)
    }


def test_text_problems(source: str) -> list[str]:
    try:
        functions = test_functions(source)
    except SyntaxError as error:
        return [f"the test is not valid Python: {error}"]
    found = [f"{name} asserts nothing" for name, node in functions.items() if not assertions(node)]
    if len(source.splitlines()) > MAX_TEST_LINES:
        found.append(f"the test file has more than {MAX_TEST_LINES} lines")
    words = forbidden_words(source)
    if words:
        found.append("forbidden in a test: " + ", ".join(sorted(words)))
    return found


def case_problems(task: Task, cases: Any, functions: set[str]) -> list[str]:
    expected = set(range(1, len(task["cases"]) + 1))
    if not isinstance(cases, dict) or set(cases) != expected:
        return [f"draft `cases` must have exactly the numbers {sorted(expected)}"]
    found, states = [], set()
    for number, entry in cases.items():
        entry = entry if isinstance(entry, dict) else {}
        tests = entry.get("tests") or []
        states.add(entry.get("now"))
        if entry.get("now") not in ("fail", "pass"):
            found.append(f"case {number}: `now` must be fail or pass")
        if not isinstance(tests, list) or not tests:
            found.append(f"case {number}: no test")
        else:
            missing = [str(name) for name in tests if name not in functions]
            if missing:
                found.append(f"case {number}: unknown tests {', '.join(missing)}")
    if "fail" not in states:
        found.append("at least one case must be `now: fail`")
    return found


def draft_problems(backlog: Backlog, task: Task, front: dict[str, Any], body: str) -> list[str]:
    found = []
    if not body or len(body) > MAX_BODY_CHARS:
        found.append(f"card text must have 1 to {MAX_BODY_CHARS} characters")
    if as_list(task, "creates") and "# Interface" not in body:
        found.append("a card that creates a file needs a `# Interface` section")
    if not re.search(r"^# Assumptions\n+\S", body, re.MULTILINE):
        found.append("card text needs an `# Assumptions` section (write `- none` if empty)")
    for key in ("read", "regression"):
        if not isinstance(front.get(key) or [], list):
            return [*found, f"`{key}` must be a list"]
    for path in as_list(front, "regression"):
        if not path.startswith("tests/") or not (backlog.root / path).is_file():
            found.append(f"regression is not an existing test file: {path}")
    if len(as_list(front, "regression")) > MAX_REGRESSION:
        found.append(f"at most {MAX_REGRESSION} regression files")
    try:
        ready = copy.deepcopy(task) | {"state": "ready", "body": body, "read": front.get("read")}
        size = len(backlog.pack(ready, (backlog.root / str(task["test"])).read_text("utf-8")))
        if size > tool.MAX_PACK_CHARS:
            found.append(f"implementer prompt has {size} characters, limit {tool.MAX_PACK_CHARS}")
    except (BacklogError, ValueError, OSError) as error:
        found.append(f"implementer prompt: {error}")
    return found


def units(source: str) -> dict[str, str]:
    """Every top-level statement of a test file, keyed by its name (or text) -> content."""
    found = {}
    for node in ast.parse(source).body:
        name = getattr(node, "name", None)
        if isinstance(node, ast.Assign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            name = ", ".join(ast.unparse(target) for target in targets)
        if not isinstance(node, ast.Import | ast.ImportFrom):
            found[name or ast.unparse(node)] = ast.dump(node)
    return found


def beyond_repair(path: str, old: str, new: str, names: list[str]) -> list[str]:
    """A test file that a card repair opened may change only in the functions that it named."""
    before, after = units(old), units(new)
    touched = [n for n in before if n not in names and before[n] != after.get(n)]
    found = []
    if touched:
        found.append(f"{path}: only {', '.join(names)} may change, not: {', '.join(touched)}")
    words = forbidden_words(new) - forbidden_words(old)
    if words or new.count("autouse") > old.count("autouse"):
        found.append(f"{path}: no new skip, autouse fixture, network or database call")
    return found


def weakened_tests(backlog: Backlog, task: Task) -> list[str]:
    found = []
    repaired = {
        path: names
        for repair in task.get("repairs") or []
        for path, names in (repair.get("tests") or {}).items()
    }
    for path in as_list(task, "updates_tests"):
        old = subprocess.run(
            ["git", "show", f"HEAD:{path}"],
            cwd=backlog.root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        new = (backlog.root / path).read_text(encoding="utf-8")
        if new == old:
            found.append(f"{path}: the card says that this old test must change, but it did not")
        before, after = test_functions(old), test_functions(new)
        lost = [n for n in before if n not in after or assertions(after[n]) < assertions(before[n])]
        if lost:
            found.append(f"{path}: tests removed or weakened: {', '.join(lost)}")
        if path in repaired:
            found += beyond_repair(path, old, new, repaired[path])
    return found


def run_tests(root: Path, paths: list[str], *options: str) -> tuple[int, str, Results]:
    """Exit code, output tail and `test name -> [(outcome, message)]`."""
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.xml"
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        command += [f"--junitxml={report}", *options, *paths]
        try:
            done = subprocess.run(
                command,
                cwd=root,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=TEST_SECONDS,
                env={**os.environ, "PYTHONPATH": f"{root / 'src'}{os.pathsep}{root}"},
            )
        except subprocess.TimeoutExpired:
            return 124, f"the tests ran longer than {TEST_SECONDS} s", {}
        results: Results = {}
        if report.is_file():
            for case in ET.parse(report).iter("testcase"):
                outcome, message = "pass", ""
                for child in case:
                    if child.tag in ("failure", "error", "skipped"):
                        outcome = child.tag
                        message = f"{child.get('message', '')}\n{child.text or ''}"
                name = str(case.get("name")).split("[")[0]
                results.setdefault(name, []).append((outcome, message))
    return done.returncode, "\n".join(done.stdout.splitlines()[-tool.TAIL_LINES :]), results


def outcome_problems(task: Task, cases: dict[int, Any], results: Results) -> list[str]:
    """Compare what each case claims with what really happened on the current code."""
    names = {name for entry in cases.values() for name in entry["tests"]}
    own = [Path(path).stem for path in tool.allowed_paths(task)]
    if not names & set(results):  # the module could not be imported
        text = "\n".join(message for runs in results.values() for _, message in runs)
        kinds = r"^E\s+(ModuleNotFoundError|ImportError|FileNotFoundError).*"
        missing = re.search(kinds, text, re.MULTILINE)
        if not missing or not any(name in missing[0] for name in own):
            return ["the test file does not load for a reason that is not the missing behaviour"]
        if any(entry["now"] == "pass" for entry in cases.values()):
            return [
                "`now: pass` tests cannot run: import new names inside the tests that need them"
            ]
        return []
    found = []
    for number, entry in cases.items():
        runs = [run for name in entry["tests"] for run in results.get(name, [("missing", "")])]
        failed = [message for outcome, message in runs if outcome == "failure"]
        if any(outcome in ("error", "skipped", "missing") for outcome, _ in runs):
            found.append(f"case {number}: a test did not run (fixture error, skip or missing)")
        elif entry["now"] == "pass" and failed:
            found.append(f"case {number}: says `now: pass` but fails")
        elif entry["now"] == "fail" and not failed:
            found.append(f"case {number}: says `now: fail` but passes on the current code")
        for message in failed:
            first = message.strip().split("\n")[0]
            if BROKEN_TEST.match(first) and not any(name in first for name in own):
                found.append(f"case {number}: broken test, not missing behaviour: {first}")
    return found


def judge(backlog: Backlog, task: Task) -> tuple[list[str], str]:
    """Problems and the test tail. An empty list means the RED test may be frozen."""
    root, test = backlog.root, str(task["test"])
    if task not in waiting(backlog):
        return [f"{task['id']} takes no RED test now; see `next`"], ""
    writable = {test, draft_path(task), *as_list(task, "updates_tests")}
    outside = [path for path in tool.changed_files(root) if path not in writable]
    if outside:
        return ["changed files that a RED author must not touch: " + ", ".join(outside)], ""
    if not (root / test).is_file():
        return [f"test is missing: {test}"], ""
    try:
        front, body = read_draft(root / draft_path(task))
    except BacklogError as error:
        return [str(error)], ""
    source = (root / test).read_text(encoding="utf-8")
    found = test_text_problems(source)
    if found:
        return found, ""
    functions = set(test_functions(source))
    found = case_problems(task, front.get("cases"), functions)
    missing = [name for name in as_list(task, "test_names") if name not in functions]
    if missing:
        found.append("the card asks for tests with these names: " + ", ".join(missing))
    found += draft_problems(backlog, task, front, body) + weakened_tests(backlog, task)
    if found:
        return found, ""
    tool.tidy(root, [test, *as_list(task, "updates_tests")])
    files = " ".join([test, *as_list(task, "updates_tests")])
    for command in (f"ruff check {files}", f"ruff format --check {files}"):
        code, tail = tool.run(command, root)
        if code:
            return [f"failed: {command}"], tail
    _, tail, results = run_tests(root, [test])
    found = outcome_problems(task, front["cases"], results) if results else ["no test result"]
    regression = as_list(front, "regression")
    if not found and regression:
        code, output, _ = run_tests(root, regression)
        if code:
            return ["a regression file fails already on the current code"], output
    return found, tail


def report(backlog: Backlog, task: Task) -> tuple[bool, str]:
    problems, tail = judge(backlog, task)
    lines = [
        f"STATUS: {'FAILED' if problems else 'EXECUTED'}",
        f"TASK: {task['id']} (RED)",
        "PROBLEMS:",
        *([f"- {text}" for text in problems] or ["- none"]),
        "TEST_TAIL (failures are expected here):",
        tail,
    ]
    return not problems, "\n".join(lines)


# ----------------------------------------------------------------- accept
ACCEPTED = ("read", "regression", "red_author", "body")  # what `accept` adds to a card


def updated_model(
    text: str, task_id: str, fields: dict[str, Any], drop: tuple[str, ...] = ACCEPTED
) -> str:
    """Set `fields` in one task block, remove `drop`, and leave every other line as it is."""
    gone = {"state", *drop, *fields}
    lines = text.splitlines()
    start = lines.index(f"  - id: {task_id}")
    end = start + 1
    while end < len(lines) and (lines[end].startswith("    ") or not lines[end]):
        end += 1
    while not lines[end - 1]:
        end -= 1
    kept, dropping = [], False
    for line in lines[start:end]:
        if re.match(r"    \w+:", line):  # a key; the lines of its value are deeper
            dropping = line.strip().split(":")[0] in gone
        if not dropping:
            kept.append(line)
    added = [
        f"    {key}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}"
        for key, value in fields.items()
        if key not in ("state", "body")
    ]
    # a fixed place for `state` keeps merges of an accepted or reopened card simple
    place = next(i for i, line in enumerate(kept) if line.startswith("    issue:")) + 1
    kept.insert(place, f"    state: {fields['state']}")
    body = []
    if "body" in fields:
        body = ["    body: |", *(f"      {line}".rstrip() for line in fields["body"].splitlines())]
    return "\n".join([*lines[:start], *kept, *added, *body, *lines[end:]]) + "\n"


def accept(backlog: Backlog, task: Task) -> str:
    passed, text = report(backlog, task)
    if not passed:
        raise BacklogError(text)
    root = backlog.root
    front, body = read_draft(root / draft_path(task))
    for path in backlog.frozen_tests(task):
        tool.freeze(backlog, task, root / path)
    (root / str(task["test"])).unlink()  # `start` copies it back from red/
    for path in as_list(task, "updates_tests"):
        old = subprocess.run(["git", "show", f"HEAD:{path}"], cwd=root, check=True, stdout=-1)
        (root / path).write_bytes(old.stdout)
    model = backlog.spec / "model/backlog.yaml"
    fields = {
        "state": "ready",
        "red_author": json.dumps(os.environ.get("QWEN4_RED_MODEL") or "local-llm"),
        "read": as_list(front, "read"),
        "regression": as_list(front, "regression"),
        "body": body,
    }
    model.write_text(
        updated_model(model.read_text(encoding="utf-8"), str(task["id"]), fields), encoding="utf-8"
    )
    fresh = Backlog(root)
    problems = fresh.problems()
    if problems:
        raise BacklogError("\n".join(problems))
    tool.render(fresh, check=False)
    return f"{task['id']} ready"


def reopen(backlog: Backlog, task: Task) -> str:
    """Undo `accept`: a frozen test turned out to be wrong and must be written again."""
    task_id = str(task["id"])
    if task["state"] == "needs_red":
        return f"{task_id} already needs a RED test"
    if task["state"] != "ready":
        raise BacklogError(f"{task_id} is {task['state']}; only a ready card can be reopened")
    frozen = backlog.frozen_tests(task)
    in_use = {
        backlog.red_file(key, path)
        for other in backlog.tasks
        if other["id"] != task_id and other.get("test")
        for path, key in backlog.frozen_tests(other).items()
        if key in backlog.hashes
    }
    for path, key in frozen.items():
        copy_of_test = backlog.red_file(key, path)
        backlog.hashes.pop(key, None)
        if copy_of_test not in in_use:
            copy_of_test.unlink(missing_ok=True)
    tool.write_hashes(backlog)
    (backlog.root / draft_path(task)).unlink(missing_ok=True)
    model = backlog.spec / "model/backlog.yaml"
    fields: dict[str, Any] = {"state": "needs_red"}
    fields |= {key: as_list(task, key) for key in ("read", "regression") if task.get(key)}
    model.write_text(updated_model(model.read_text("utf-8"), task_id, fields), encoding="utf-8")
    tool.render(Backlog(backlog.root), check=False)
    return f"{task_id} needs a new RED test"


# ---------------------------------------------------------------- mutants
def changed_lines(root: Path, path: str) -> set[int]:
    """Lines of `path` that differ from HEAD; every line for a new file."""
    total = len((root / path).read_text(encoding="utf-8").splitlines())
    known = subprocess.run(["git", "cat-file", "-e", f"HEAD:{path}"], cwd=root, capture_output=True)
    if known.returncode:
        return set(range(1, total + 1))
    diff = subprocess.run(
        ["git", "diff", "-U0", "HEAD", "--", path],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    found: set[int] = set()
    for first, count in re.findall(r"^@@ .*? \+(\d+)(?:,(\d+))? @@", diff, re.MULTILINE):
        found |= set(range(int(first), int(first) + int(count or 1)))
    return found


def reverted(root: Path, path: str) -> list[tuple[int, str]]:
    """(line, source) with one changed place put back to HEAD at a time.

    This also covers a changed function call, which `mutate` never touches. Places that hold only
    imports, comments or a new top-level definition are left out: undoing them proves nothing.
    """
    shown = subprocess.run(["git", "show", f"HEAD:{path}"], cwd=root, capture_output=True)
    if shown.returncode:
        return []
    old = shown.stdout.decode("utf-8").splitlines(keepends=True)
    new = (root / path).read_text(encoding="utf-8").splitlines(keepends=True)
    found = []
    for kind, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        lines = [line for line in old[a:b] + new[c:d] if line.strip()]
        if kind == "equal" or all(re.match(r"\s*#|import |from ", line) for line in lines):
            continue
        if any(re.match(r"def |class |async def |@", line) for line in new[c:d]):
            continue
        source = "".join(new[:c] + old[a:b] + new[d:])
        try:
            same = ast.dump(ast.parse(source)) == ast.dump(ast.parse("".join(new)))
        except SyntaxError:
            continue
        if not same:
            found.append((c + 1, source))
    return found


def mutate(node: ast.AST) -> bool:
    """Change one node in place. False when this node has no mutation."""
    if isinstance(node, ast.Compare) and type(node.ops[0]) in SWAPS:
        node.ops[0] = SWAPS[type(node.ops[0])]()  # type: ignore[call-overload]
    elif isinstance(node, ast.BinOp | ast.BoolOp) and type(node.op) in SWAPS:
        node.op = SWAPS[type(node.op)]()  # type: ignore[assignment]
    elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
        node.value = not node.value
    elif isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        node.value = node.value + 1
    elif isinstance(node, ast.If):
        node.test = ast.UnaryOp(ast.Not(), node.test)
    else:
        return False
    return True


def mutations(source: str, lines: set[int]) -> list[tuple[int, str]]:
    """(line, mutated source) for every possible small error on the given lines."""
    found = []
    for index, node in enumerate(ast.walk(ast.parse(source))):
        line = getattr(node, "lineno", 0)
        if line not in lines:
            continue
        tree = ast.parse(source)
        if mutate(list(ast.walk(tree))[index]):
            found.append((line, ast.unparse(ast.fix_missing_locations(tree))))
    return sorted(found)


def mutants(backlog: Backlog, task: Task) -> str:
    """Run the RED test against small errors in a temporary copy of the repository."""
    root = backlog.root
    paths = [p for p in tool.allowed_paths(task) if p.endswith(".py") and (root / p).is_file()]
    chosen = [
        (path, f"{line} (change undone)", text)
        for path in paths
        for line, text in reverted(root, path)
    ][:MAX_MUTANTS]
    pool = [
        (path, str(line), text)
        for path in paths
        for line, text in mutations((root / path).read_text("utf-8"), changed_lines(root, path))
    ]
    room = min(len(pool), MAX_MUTANTS - len(chosen))
    chosen += [pool[int(index * len(pool) / room)] for index in range(room)]
    if not chosen:
        return "MUTANTS: 0/0"
    listed = subprocess.run(
        ["git", "ls-files", "-coz", "--exclude-standard"], cwd=root, check=True, capture_output=True
    ).stdout.decode()
    workers = max(1, min(MAX_WORKERS, (os.cpu_count() or 1) // 2, len(chosen)))
    with tempfile.TemporaryDirectory() as folder:
        copies = [Path(folder) / str(index) for index in range(workers)]
        copy_root = copies[0]
        for name in filter(None, listed.split("\0")):
            if (root / name).is_file():
                (copy_root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / name, copy_root / name)
        test = str(task["test"])
        code, tail, _ = run_tests(copy_root, [test], "-x")
        if code:
            raise BacklogError(f"the test fails without any mutation:\n{tail}")
        for other in copies[1:]:
            shutil.copytree(copy_root, other)

        def survivors(index: int) -> list[tuple[int, str]]:
            found = []  # every worker has its own copy, so that no change meets another one
            for number in range(index, len(chosen), workers):
                path, line, text = chosen[number]
                (copies[index] / path).write_text(text, encoding="utf-8")
                if run_tests(copies[index], [test], "-x")[0] == 0:
                    found.append((number, f"{path}:{line}"))
                shutil.copyfile(root / path, copies[index] / path)
            return found

        with ThreadPoolExecutor(workers) as pool_of_workers:
            parts = list(pool_of_workers.map(survivors, range(workers)))
    survived = [place for _, place in sorted(item for part in parts for item in part)]
    lines = [f"MUTANTS: {len(chosen) - len(survived)}/{len(chosen)}"]
    return "\n".join(lines + [f"SURVIVED: {place}" for place in survived])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("next")
    for name in ("pack", "check", "accept", "reopen", "mutants"):
        commands.add_parser(name).add_argument("task")
    args = parser.parse_args(argv)
    try:
        backlog = Backlog(args.repo_root.resolve())
        if args.command == "next":
            for task in waiting(backlog):
                print(f"{task['id']} #{task['issue']} {task['title']}")
            return 0
        task = backlog.task(args.task)
        if args.command == "check":
            passed, text = report(backlog, task)
            print(text)
            return 0 if passed else 1
        actions = {"pack": pack, "accept": accept, "reopen": reopen, "mutants": mutants}
        print(actions[args.command](backlog, task))
    except BacklogError as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
