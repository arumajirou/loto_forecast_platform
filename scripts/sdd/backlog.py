#!/usr/bin/env python3
"""Drive the local-LLM backlog of spec 020 from one YAML model.

validate               check the model
render [--check]       generate cards, board and tasks.yaml
next                   list startable cards
pack TASK              print the context pack
start TASK             copy the frozen test into tests/ and print the context pack
check TASK             judge the working tree and print the fixed report
reviewed TASK [TASK..]  record an independent review of finished cards
freeze TASK TEST_FILE  register a reviewed RED test and its hash (RED author only)
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

SPEC = Path("specs/020-local-llm-delivery")
SPEC_ID = "020-local-llm-delivery"
STATES = ("ready", "needs_red", "needs_owner", "needs_runtime", "done")
STATUS = {
    "ready": "EXECUTION_PENDING",
    "needs_red": "PROPOSED",
    "needs_owner": "BLOCKED",
    "needs_runtime": "BLOCKED",
    "done": "EXECUTED",  # VERIFIED only with `reviewed: true`
}


def status(task: dict[str, Any]) -> str:
    return "VERIFIED" if task["state"] == "done" and task.get("reviewed") else STATUS[task["state"]]


FORBIDDEN = ("tests/", "uv.lock", "pyproject.toml", ".github/", "specs/020-local-llm-delivery/")
MAX_FILES = 3
MAX_PACK_CHARS = 32_000  # about 8k tokens of English and code
TAIL_LINES = 25
RED_TASK = "T-5000"

Task = dict[str, Any]


class BacklogError(Exception):
    """The model or the working tree breaks the contract."""


def digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def as_list(task: Task, key: str) -> list[str]:
    return [str(item) for item in task.get(key) or []]


def symbol_span(source: str, name: str) -> tuple[int, int] | None:
    """First and last line of `function`, `Class`, `Class.method` or a module constant."""
    body: list[ast.stmt] = ast.parse(source).body
    span = None
    for part in name.split("."):
        for node in body:
            targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", 0)]
            names = [getattr(node, "name", None), *(getattr(t, "id", None) for t in targets)]
            if part in names:
                break
        else:
            return None
        decorators = getattr(node, "decorator_list", [])
        first = min([node.lineno, *(item.lineno for item in decorators)])
        span = (first, node.end_lineno or node.lineno)
        body = getattr(node, "body", [])
    return span


def allowed_paths(task: Task) -> list[str]:
    return as_list(task, "creates") + as_list(task, "edits")


class Backlog:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.spec = root / SPEC
        model = yaml.safe_load((self.spec / "model/backlog.yaml").read_text(encoding="utf-8"))
        self.model: dict[str, Any] = model
        self.issues: list[dict[str, Any]] = model["issues"]
        self.tasks: list[Task] = model["tasks"]
        self.by_id = {str(task["id"]): task for task in self.tasks}
        lock = self.spec / "model/red_hashes.yaml"
        self.hashes: dict[str, str] = (
            (yaml.safe_load(lock.read_text(encoding="utf-8")) or {}) if lock.is_file() else {}
        )

    def task(self, task_id: str) -> Task:
        if task_id not in self.by_id:
            raise BacklogError(f"unknown task: {task_id}")
        return self.by_id[task_id]

    def red_path(self, task: Task) -> Path:
        return self.red_file(str(task["id"]), str(task["test"]))

    def frozen_tests(self, task: Task) -> dict[str, str]:
        """Path under tests/ -> key in red_hashes.yaml: the RED test, then updated old tests."""
        task_id = str(task["id"])
        extra = {path: f"{task_id}:{path}" for path in as_list(task, "updates_tests")}
        return {str(task["test"]): task_id, **extra}

    def red_file(self, key: str, path: str) -> Path:
        """Frozen copy of `path`, in the folder of its card, so equal names never collide."""
        new = self.spec / "red" / key.split(":")[0] / path
        old = self.spec / "red" / Path(path).name  # tests that were frozen before the folders
        return old if key in self.hashes and not new.is_file() and old.is_file() else new

    def ancestors(self, task_id: str) -> set[str]:
        seen: set[str] = set()
        stack = as_list(self.by_id[task_id], "depends_on")
        while stack:
            current = stack.pop()
            if current not in seen and current in self.by_id:
                seen.add(current)
                stack.extend(as_list(self.by_id[current], "depends_on"))
        return seen

    # ------------------------------------------------------------ validate
    def problems(self) -> list[str]:
        found: list[str] = []
        numbers = {issue["number"] for issue in self.issues}
        excluded = set(self.model.get("excluded_issues") or {})
        if numbers & excluded:
            found.append(f"excluded issues are listed: {sorted(numbers & excluded)}")
        if len(self.by_id) != len(self.tasks):
            found.append("duplicate task ids")
        for issue in self.issues:
            if not any(task["issue"] == issue["number"] for task in self.tasks):
                found.append(f"issue {issue['number']}: no task")
            for dep in issue["depends_on"]:
                if dep not in numbers:
                    found.append(f"issue {issue['number']}: unknown dependency {dep}")
        for task in self.tasks:
            found.extend(f"{task['id']}: {text}" for text in self._task_problems(task, numbers))
        return found

    def _task_problems(self, task: Task, numbers: set[int]) -> list[str]:
        found: list[str] = []
        task_id, state = str(task["id"]), task.get("state")
        number = task["issue"]
        if number not in numbers:
            return [f"unknown issue {number}"]
        low = 5000 + (number - 480) * 10
        if not re.fullmatch(r"T-\d{4}", task_id) or not low < int(task_id[2:]) < low + 10:
            found.append("id does not match the issue number")
        if state not in STATES:
            found.append(f"unknown state {state}")
        for dep in as_list(task, "depends_on"):
            if dep not in self.by_id:
                found.append(f"unknown dependency {dep}")
        ancestors = self.ancestors(task_id)
        if task_id in ancestors:
            found.append("dependency cycle")
        if not task.get("goal") or not task.get("title"):
            found.append("goal and title are required")
        made = {p for dep in ancestors for p in as_list(self.by_id[dep], "creates")}
        needed = as_list(task, "edits") + [r.split(":")[0] for r in as_list(task, "read")]
        for path in needed:
            if path not in made and not (self.root / path).is_file():
                found.append(f"path does not exist and no dependency creates it: {path}")
        if state != "done":
            for path in as_list(task, "creates"):
                if (self.root / path).exists() and not self._started(task):
                    found.append(f"path to create exists already: {path}")
        if task.get("owner") == "operator":
            return found
        if len(allowed_paths(task)) not in range(1, MAX_FILES + 1):
            found.append(f"a card may change 1 to {MAX_FILES} files")
        for path in allowed_paths(task):
            if path.startswith(FORBIDDEN):
                found.append(f"forbidden path: {path}")
        if not str(task.get("test", "")).startswith("tests/"):
            found.append("test under tests/ is required")
        if state == "needs_red" and not task.get("cases"):
            found.append("needs_red requires cases")
        if state in ("ready", "done"):
            if not task.get("body"):
                found.append("ready requires body")
            for path, key in self.frozen_tests(task).items():
                red = self.red_file(key, path)
                if not red.is_file():
                    found.append(f"missing RED test {red.name}")
                elif self.hashes.get(key) != digest(red):
                    found.append(f"RED hash mismatch for {red.name}")
            for path in as_list(task, "regression"):
                if not (self.root / path).exists():
                    found.append(f"missing regression path {path}")
        return found

    def _started(self, task: Task) -> bool:
        return bool(task.get("test")) and (self.root / str(task["test"])).is_file()

    # -------------------------------------------------------------- render
    def card(self, task: Task) -> str:
        task_id = str(task["id"])
        operator = task.get("owner") == "operator"
        front: dict[str, Any] = {
            "id": task_id,
            "issue": task["issue"],
            "spec": f"{SPEC}/requirements.md",
            "owner": "operator" if operator else "local-llm",
            "state": task["state"],
            "status": status(task),
            "depends_on": as_list(task, "depends_on"),
            "allowed_paths": allowed_paths(task),
        }
        if not operator:
            front["test"] = task["test"]
            front["test_hash"] = self.hashes.get(task_id, "")
            if task.get("red_author"):
                front["red_author"] = task["red_author"]
            if as_list(task, "updates_tests"):
                front["also_frozen"] = as_list(task, "updates_tests")
            front["max_repairs"] = 5
            front["done_when"] = f"uv run --no-sync python scripts/sdd/backlog.py check {task_id}"
        head = yaml.safe_dump(front, sort_keys=False, allow_unicode=True, width=1000)
        lines = [f"---\n{head}---", "<!-- Generated by scripts/sdd/backlog.py. Do not edit. -->"]
        lines += [f"# {task_id} {task['title']}", "", "# Goal", str(task["goal"]), ""]
        if task["state"] == "needs_red":
            lines += [
                "**Not startable.** The RED author writes the test for these cases first.",
                "",
            ]
        elif task["state"] in ("needs_owner", "needs_runtime"):
            lines += ["**Not a local-LLM card.** The operator performs or approves this step.", ""]
        if task.get("cases"):
            lines += ["# Test cases", *[f"- {case}" for case in task["cases"]], ""]
        if task.get("notes"):
            lines += ["# Notes", str(task["notes"]), ""]
        if task.get("repairs"):
            lines += [
                "# Card repairs by the local LLM (they never replace the goal or a test case)",
                *[f"- {item['stage']}: {item['reason']}" for item in task["repairs"]],
                "",
            ]
        if task.get("red_wait"):
            lines += [f"**The RED test waits for the operator:** {task['red_wait']}", ""]
        if task.get("body"):
            lines += [str(task["body"]).rstrip(), ""]
            lines += [
                "# Steps",
                "1. Edit only `allowed_paths`. The test file is already in place; never edit it.",
                f"2. Run `uv run --no-sync pytest -q -x {task['test']}` until it passes.",
                "3. Run the `done_when` command. It also formats your files."
                " Its report, unchanged, is your final message.",
                "4. Stop with BLOCKED after 5 repairs, or when the same failure appears twice.",
                "",
            ]
        return "\n".join(lines)

    def board(self) -> str:
        lines = [
            "# Backlog board",
            "",
            "<!-- Generated by scripts/sdd/backlog.py. Do not edit. -->",
            "",
            "| 順番 | Issue | 優先度 | 内容 | 依存 | 着手可 | テスト待ち | 判断待ち | 完了 |",
            "|---:|---|---|---|---|---:|---:|---:|---:|",
        ]
        for issue in self.issues:
            states = [t["state"] for t in self.tasks if t["issue"] == issue["number"]]
            waiting = states.count("needs_owner") + states.count("needs_runtime")
            deps = ", ".join(f"#{n}" for n in issue["depends_on"]) or "なし"
            lines.append(
                f"| {issue['wave']} | #{issue['number']} | {issue['priority']} | {issue['title']} "
                f"| {deps} | {states.count('ready')} | {states.count('needs_red')} "
                f"| {waiting} | {states.count('done')} |"
            )
        for issue in self.issues:
            lines += ["", f"## #{issue['number']} {issue['title']}", ""]
            for task in self.tasks:
                if task["issue"] == issue["number"]:
                    mark = "x" if task["state"] == "done" else " "
                    deps = ", ".join(as_list(task, "depends_on"))
                    suffix = f" (after {deps})" if deps else ""
                    lines.append(
                        f"- [{mark}] [{task['id']}](cards/{task['id']}.md) `{task['state']}` "
                        f"{task['title']}{suffix}"
                    )
        return "\n".join(lines) + "\n"

    def tasks_yaml(self) -> str:
        frozen = {
            self.red_file(key, path).relative_to(self.root).as_posix(): self.hashes[key]
            for task in self.tasks
            if task.get("test")
            for path, key in self.frozen_tests(task).items()
            if key in self.hashes
        }
        for own in ("tests/sdd/test_backlog.py", "tests/sdd/test_red.py"):
            if (self.root / own).is_file():
                frozen[own] = digest(self.root / own)
        rows: list[dict[str, Any]] = [
            {
                "id": RED_TASK,
                "title": "Backlog tooling and frozen RED tests",
                "owner": "claude",
                "status": "EXECUTED",
                "depends_on": [],
                "test_hash": frozen,
            }
        ]
        rows += [
            {
                "id": task["id"],
                "title": task["title"],
                "owner": "human" if task.get("owner") == "operator" else "local-llm",
                "status": status(task),
                "depends_on": as_list(task, "depends_on"),
                "card": f"cards/{task['id']}.md",
            }
            for task in self.tasks
        ]
        text = yaml.safe_dump(
            {"spec": SPEC_ID, "tasks": rows}, sort_keys=False, allow_unicode=True, width=1000
        )
        return "# Generated by scripts/sdd/backlog.py. Do not edit.\n" + text

    def outputs(self) -> dict[Path, str]:
        files = {self.spec / f"cards/{task['id']}.md": self.card(task) for task in self.tasks}
        files[self.spec / "board.md"] = self.board()
        files[self.spec / "tasks.yaml"] = self.tasks_yaml()
        return files

    # ----------------------------------------------------------- execution
    def startable(self) -> list[Task]:
        return [
            task
            for task in self.tasks
            if task["state"] == "ready"
            and all(self.by_id[dep]["state"] == "done" for dep in as_list(task, "depends_on"))
        ]

    def excerpt(self, reference: str) -> str:
        path, _, span = reference.partition(":")
        if not (self.root / path).is_file():
            raise BacklogError(f"{path} does not exist yet; finish the dependencies first")
        source = (self.root / path).read_text(encoding="utf-8")
        lines = source.splitlines()
        first, last = 1, len(lines)
        if span.startswith(":"):
            found = symbol_span(source, span[1:])
            if found is None:
                raise BacklogError(f"{path} has no {span[1:]}")
            first, last = found
        elif span:
            first, last = (int(part) for part in span.split("-"))
        body = "\n".join(lines[first - 1 : last])
        return f"## {path} lines {first}-{min(last, len(lines))}\n```\n{body}\n```\n"

    def pack(self, task: Task, test: str | None = None) -> str:
        if task["state"] != "ready":
            raise BacklogError(f"{task['id']} is {task['state']}, not ready")
        rules = (self.spec / "implementer-rules.md").read_text(encoding="utf-8")
        if test is None:
            test = self.red_path(task).read_text(encoding="utf-8")
        parts = [rules, self.card(task), f"# Frozen test: {task['test']}\n```python\n{test}```\n"]
        if as_list(task, "read"):
            parts += ["# Current code", *[self.excerpt(item) for item in as_list(task, "read")]]
        text = "\n".join(parts)
        if len(text) > MAX_PACK_CHARS:
            raise BacklogError(f"context pack has {len(text)} chars, limit {MAX_PACK_CHARS}")
        return text

    def start(self, task: Task) -> str:
        if task not in self.startable():
            raise BacklogError(f"{task['id']} is not startable; see `next`")
        frozen = self.frozen_tests(task)
        for path in changed_files(self.root):  # a second `start` before any work is harmless
            file = self.root / path
            if (
                path not in frozen
                or not file.is_file()
                or digest(file) != self.hashes[frozen[path]]
            ):
                raise BacklogError(
                    f"the working tree is not clean ({path}); use a fresh worktree, "
                    f"or `pack {task['id']}` to print the prompt again"
                )
        text = self.pack(task)
        for path, key in frozen.items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.red_file(key, path), target)
        return text

    def check(self, task: Task) -> tuple[bool, str]:
        test = str(task["test"])
        changed = changed_files(self.root)
        frozen = self.frozen_tests(task)
        product = [path for path in changed if path not in frozen]
        broken = [
            path
            for path, key in frozen.items()
            if (self.root / path).is_file() and digest(self.root / path) != self.hashes.get(key)
        ]
        outside = [path for path in product if path not in allowed_paths(task)]
        blocker = ""
        if task["state"] != "ready":
            blocker = f"{task['id']} is {task['state']}, not ready"
        elif not (self.root / test).is_file():
            blocker = f"test is missing, run start first: {test}"
        elif broken:
            blocker = "frozen test was changed: " + ", ".join(broken)
        elif outside:
            blocker = "changed files outside allowed_paths: " + ", ".join(outside)
        elif not product:
            blocker = "no product file was changed"
        command, code, tail = "", 1, ""
        if not blocker:
            tidy(self.root, product)
            for command in self.gates(task, product):
                code, tail = run(command, self.root)
                if code:
                    break
        report = [
            f"STATUS: {'EXECUTED' if code == 0 else 'BLOCKED' if blocker else 'FAILED'}",
            f"TASK: {task['id']}",
            f"CHANGED_FILES: {', '.join(changed) or 'none'}",
            f"COMMAND: {command or 'none'}",
            f"EXIT_CODE: {code}",
            f"BLOCKER: {blocker or 'none'}",
            "TEST_TAIL:",
            tail,
        ]
        return code == 0, "\n".join(report)

    def gates(self, task: Task, product: list[str]) -> list[str]:
        python = [path for path in product if path.endswith(".py")]
        commands = []
        if python:
            joined = " ".join(python)
            commands += [f"ruff check {joined}", f"ruff format --check {joined}"]
        scope_file = self.root / ".github/mypy-scope.txt"
        scope = scope_file.read_text(encoding="utf-8").split() if scope_file.is_file() else []
        typed = [p for p in python if p in as_list(task, "creates") or p in scope]
        if typed:
            commands.append("mypy --follow-imports=silent " + " ".join(typed))
        frozen = list(self.frozen_tests(task))
        for tests in (frozen, [p for p in as_list(task, "regression") if p not in frozen]):
            if tests:
                commands.append(f"pytest -q -p no:cacheprovider {' '.join(tests)}")
        return commands


def changed_files(root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return sorted(entry[3:] for entry in result.stdout.split("\0") if entry)


def run(command: str, root: Path) -> tuple[int, str]:
    result = subprocess.run(
        [sys.executable, "-m", *command.split()],
        cwd=root,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return result.returncode, "\n".join(result.stdout.splitlines()[-TAIL_LINES:])


def tidy(root: Path, paths: list[str]) -> None:
    """Format and apply safe lint fixes, so that the model spends no turn on layout."""
    python = " ".join(p for p in paths if p.endswith(".py") and (root / p).is_file())
    if python:
        run(f"ruff check --fix --quiet {python}", root)
        run(f"ruff format --quiet {python}", root)


def freeze(backlog: Backlog, task: Task, source: Path) -> None:
    if task.get("owner") == "operator" or task["state"] == "done":
        raise BacklogError(f"{task['id']} takes no RED test")
    frozen = backlog.frozen_tests(task)
    exact = [path for path in frozen if (backlog.root / path).resolve() == source.resolve()]
    named = [path for path in frozen if Path(path).name == source.name]
    if len(exact or named) != 1:
        raise BacklogError(f"the test must be one of {', '.join(frozen)}")
    path = (exact or named)[0]
    key = frozen[path]
    backlog.hashes.pop(key, None)  # so that `red_file` names the folder of this card
    target = backlog.red_file(key, path)
    if source.resolve() != target.resolve():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    backlog.hashes[key] = digest(target)
    write_hashes(backlog)


def write_hashes(backlog: Backlog) -> None:
    (backlog.spec / "model/red_hashes.yaml").write_text(
        "# Written by `backlog.py freeze`. Never edit by hand.\n"
        + yaml.safe_dump(dict(sorted(backlog.hashes.items()))),
        encoding="utf-8",
    )


def mark_reviewed(backlog: Backlog, names: list[str]) -> None:
    """Record an independent review of finished cards; every other line stays as it is."""
    for task in map(backlog.task, names):
        if task["state"] != "done":
            raise BacklogError(f"{task['id']} is {task['state']}, not done")
    path = backlog.spec / "model/backlog.yaml"
    text = path.read_text(encoding="utf-8")
    for name in names:
        if not backlog.task(name).get("reviewed"):
            head = f"  - id: {name}\n"
            if text.count(head) != 1:
                raise BacklogError(f"cannot find the line of {name} in backlog.yaml")
            text = text.replace(head, f"{head}    reviewed: true\n", 1)
    path.write_text(text, encoding="utf-8")
    render(Backlog(backlog.root), check=False)


def render(backlog: Backlog, check: bool) -> list[str]:
    outputs = backlog.outputs()
    stale = [
        path
        for path, text in outputs.items()
        if not path.is_file() or path.read_text(encoding="utf-8") != text
    ]
    orphans = [p for p in (backlog.spec / "cards").glob("*.md") if p not in outputs]
    if not check:
        for path in stale:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(outputs[path], encoding="utf-8")
        for path in orphans:
            path.unlink()
    return sorted(path.relative_to(backlog.root).as_posix() for path in [*stale, *orphans])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate")
    commands.add_parser("next")
    commands.add_parser("render").add_argument("--check", action="store_true")
    for name in ("start", "pack", "check", "freeze"):
        commands.add_parser(name).add_argument("task")
    commands.choices["freeze"].add_argument("test_file", type=Path)
    commands.add_parser("reviewed").add_argument("tasks", nargs="+")
    for name in ("start", "pack"):
        commands.choices[name].add_argument(
            "--output", type=Path, help="write the prompt here; an error leaves the file as it was"
        )
    args = parser.parse_args(argv)
    try:
        backlog = Backlog(args.repo_root.resolve())
        if args.command == "freeze":
            freeze(backlog, backlog.task(args.task), args.test_file)
            print(f"{args.task} frozen {args.test_file.name}")
            return 0
        problems = backlog.problems()
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        if args.command == "reviewed":
            mark_reviewed(backlog, args.tasks)
            print(f"reviewed: {' '.join(args.tasks)}")
        elif args.command == "validate":
            print(f"OK issues={len(backlog.issues)} tasks={len(backlog.tasks)}")
        elif args.command == "next":
            for task in backlog.startable():
                print(f"{task['id']} #{task['issue']} {task['title']}")
        elif args.command == "render":
            stale = render(backlog, args.check)
            print("\n".join(stale) or "up to date")
            return 1 if args.check and stale else 0
        elif args.command == "check":
            passed, report = backlog.check(backlog.task(args.task))
            print(report)
            return 0 if passed else 1
        else:
            task = backlog.task(args.task)
            text = backlog.start(task) if args.command == "start" else backlog.pack(task)
            if args.output:
                args.output.write_text(text + "\n", encoding="utf-8")
                print(f"{args.task} -> {args.output}")
            else:
                print(text)
    except BacklogError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
