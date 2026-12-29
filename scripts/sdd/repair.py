#!/usr/bin/env python3
"""Let the local LLM repair a card of spec 020, inside limits that it cannot change.

next                       list cards with a hint that were not repaired yet
pack TASK STAGE [FILE..]   print the prompt (STAGE: pre, red or green; FILE: failure reports)
check TASK STAGE           judge the proposal
apply TASK STAGE           check, write the repair into the model and print the next step

The goal, the cases, the test path and every other field stay as they are: the proposal has no
place for them, and `check` refuses unknown keys. Each stage repairs a card at most once.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.sdd import backlog as tool  # noqa: E402
from scripts.sdd import red  # noqa: E402
from scripts.sdd.backlog import SPEC, Backlog, BacklogError, Task, as_list  # noqa: E402

STAGES = ("pre", "red", "green")
MAX_REPAIRS = 2
MAX_TESTS = 3
MAX_NOTE_CHARS = 1_500
MAX_REASON_CHARS = 600
MAX_REPORT_CHARS = 14_000
KEYS = {"verdict", "reason", "tests", "edits", "note", "frozen_line"}
LOOSER = re.compile(
    r"(?<!not )(?<!never )\b(ignore|skip|drop|omit|remove|relax|loosen|waive)\b[^.\n]{0,40}"
    r"\b(cases?|goal|assert\w*|checks?)\b"
    r"|\b(cases?|goal)\b[^.\n]{0,40}"
    r"\b(not (needed|required|apply|necessary)|optional|does not apply)\b",
    re.IGNORECASE,
)


def proposal_path(task: Task) -> str:
    return f"{SPEC}/drafts/{task['id']}.repair.yaml"


def hints(backlog: Backlog) -> dict[str, str]:
    path = backlog.spec / "model/repair-hints.yaml"
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.is_file() else {}


def refusal(backlog: Backlog, task: Task, stage: str) -> str:
    """Why this card takes no repair at this stage; empty when it does."""
    repairs = task.get("repairs") or []
    if any(item["stage"] == stage for item in repairs):
        return f"{task['id']} was repaired at stage {stage} already"
    if len(repairs) >= MAX_REPAIRS:
        return f"{task['id']} was repaired {MAX_REPAIRS} times already"
    if stage == "green":
        return "" if task["state"] == "ready" else f"{task['id']} is {task['state']}, not ready"
    return "" if task in red.waiting(backlog) else f"{task['id']} takes no RED test now"


def waiting(backlog: Backlog) -> list[Task]:
    known = hints(backlog)
    return [
        task
        for task in red.waiting(backlog)
        if task["id"] in known and not refusal(backlog, task, "pre")
    ]


def shortened(text: str) -> str:
    if len(text) <= MAX_REPORT_CHARS:
        return text
    half = MAX_REPORT_CHARS // 2
    return f"{text[:half]}\n... (cut)\n{text[-half:]}"


def pack(backlog: Backlog, task: Task, stage: str, reports: list[Path]) -> str:
    problem = refusal(backlog, task, stage)
    if problem:
        raise BacklogError(problem)
    keys = ("id", "title", "goal", "cases", "creates", "edits", "test", "updates_tests")
    extra = ("test_names", "notes", "repairs")
    card = {key: task[key] for key in (*keys, *extra) if task.get(key)}
    card["proposal"] = proposal_path(task)
    card["done_when"] = f"uv run --no-sync python scripts/sdd/repair.py check {task['id']} {stage}"
    parts = [
        (backlog.spec / "card-repair-rules.md").read_text(encoding="utf-8"),
        "# Card\n```yaml\n"
        + yaml.safe_dump(card, sort_keys=False, allow_unicode=True, width=1000)
        + "```\n",
    ]
    if task["id"] in hints(backlog):
        parts.append(f"# Hint from an earlier reading (verify it)\n{hints(backlog)[task['id']]}\n")
    issue = (backlog.spec / f"issues/{task['issue']}.md").read_text(encoding="utf-8")
    parts.append("# Issue text (background; the card covers only its goal and cases)\n" + issue)
    if stage == "green":
        text = backlog.red_path(task).read_text(encoding="utf-8")
        parts.append(f"# Frozen test: {task['test']}\n```python\n{text}```\n")
    nearby = red.related_tests(backlog.root, tool.allowed_paths(task))
    if nearby:
        parts.append("# Existing tests that name these modules\n" + "\n".join(nearby) + "\n")
    for path in reports:
        if path.is_file():
            text = shortened(path.read_text(encoding="utf-8", errors="replace"))
            parts.append(f"# Failure report: {path.name}\n````\n{text}\n````\n")
    return "\n".join(parts)


# ------------------------------------------------------------------ judge
def test_problems(backlog: Backlog, task: Task, entry: Any) -> list[str]:
    if not isinstance(entry, dict) or set(entry) != {"path", "change", "line", "contradicts"}:
        return ["each entry of `tests` needs exactly: path, change, line, contradicts"]
    path, line = str(entry["path"]), str(entry["line"]).strip()
    file = (backlog.root / path).resolve()
    if ".." in path or not path.startswith("tests/") or path.startswith("tests/sdd/"):
        return [f"{path}: only old tests under tests/ (not tests/sdd/) may be named"]
    if not re.fullmatch(r"test_\w+\.py", file.name) or not file.is_file():
        return [f"{path}: not an existing test file"]
    if path in (str(task["test"]), *as_list(task, "updates_tests")):
        return [f"{path}: the card may change this test already"]
    for other in backlog.tasks:
        if other["state"] == "ready" and path in as_list(other, "updates_tests"):
            return [f"{path}: {other['id']} has a frozen version of it; finish that card first"]
    source = file.read_text(encoding="utf-8")
    known = red.units(source)
    names = entry["change"] if isinstance(entry["change"], list) else []
    if not names or any(name not in known for name in names):
        return [f"{path}: `change` must name top-level functions, classes or constants of it"]
    spans = [tool.symbol_span(source, name) for name in names]
    lines = source.splitlines()
    inside = [text.strip() for span in spans if span for text in lines[span[0] - 1 : span[1]]]
    if len(line) < 8 or line not in inside:
        return [f"{path}: `line` must be one whole line inside {', '.join(names)}"]
    if entry["contradicts"] not in ("goal", *range(1, len(task.get("cases") or []) + 1)):
        return [f"{path}: `contradicts` must be `goal` or a case number"]
    return []


def edit_problems(backlog: Backlog, task: Task, path: str) -> list[str]:
    good = path.startswith("src/loto/") and path.endswith(".py") and ".." not in path
    if not good or not (backlog.root / path).is_file():
        return [f"{path}: only an existing Python file under src/loto/ may be added to `edits`"]
    if path in tool.allowed_paths(task):
        return [f"{path}: the card may change this file already"]
    return []


def read_proposal(backlog: Backlog, task: Task) -> dict[str, Any]:
    path = backlog.root / proposal_path(task)
    if not path.is_file():
        raise BacklogError(f"proposal is missing: {proposal_path(task)}")
    try:
        proposal = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise BacklogError(f"the proposal is not valid YAML: {error}") from error
    if not isinstance(proposal, dict) or set(proposal) - KEYS:
        raise BacklogError(
            f"the proposal may contain only: {', '.join(sorted(KEYS))}. "
            "The goal, the cases and every other field cannot be changed"
        )
    return proposal


def repaired(task: Task, stage: str, proposal: dict[str, Any]) -> dict[str, Any]:
    """The fields of the card that this repair writes."""
    tests = {str(entry["path"]): list(entry["change"]) for entry in proposal.get("tests") or []}
    record: dict[str, Any] = {"stage": stage, "reason": " ".join(str(proposal["reason"]).split())}
    if tests:
        record["tests"] = tests
        record["evidence"] = [
            {key: entry[key] for key in ("path", "line", "contradicts")}
            for entry in proposal["tests"]
        ]
    for key in ("edits", "note", "frozen_line"):
        if proposal.get(key):
            record[key] = proposal[key]
    fields: dict[str, Any] = {"repairs": [*(task.get("repairs") or []), record]}
    if tests:
        fields["updates_tests"] = [*as_list(task, "updates_tests"), *tests]
    if proposal.get("edits"):
        fields["edits"] = [*as_list(task, "edits"), *map(str, proposal["edits"])]
    if proposal.get("note"):
        note = f"Added by a card repair ({stage}): {str(proposal['note']).strip()}"
        fields["notes"] = f"{task.get('notes') or ''}\n\n{note}".strip()
    return fields


def content_problems(backlog: Backlog, task: Task, stage: str, plan: dict[str, Any]) -> list[str]:
    verdict, note = plan.get("verdict"), plan.get("note") or ""
    tests, edits = plan.get("tests") or [], plan.get("edits") or []
    reason = plan.get("reason")
    if verdict not in ("card", "test", "none"):
        return ["`verdict` must be card, test or none"]
    if not isinstance(reason, str) or not 20 <= len(reason) <= MAX_REASON_CHARS:
        return [f"`reason` needs 20 to {MAX_REASON_CHARS} characters"]
    if not isinstance(note, str) or not isinstance(tests, list) or not isinstance(edits, list):
        return ["`note` must be text; `tests` and `edits` must be lists"]
    if verdict == "none":
        return ["verdict none takes no tests, edits or note"] if tests or edits or note else []
    if verdict == "card" and not (tests or edits or note):
        return ["verdict card needs tests, edits or note"]
    found = []
    if verdict == "test":
        line = str(plan.get("frozen_line") or "").strip()
        if stage != "green":
            return ["verdict test is only for stage green"]
        source = backlog.red_path(task).read_text(encoding="utf-8")
        if len(line) < 8 or line not in [text.strip() for text in source.splitlines()]:
            found.append("`frozen_line` must be one whole line of the frozen test")
        if not note:
            found.append("verdict test needs a note that tells the next test author what was wrong")
    elif plan.get("frozen_line"):
        found.append("`frozen_line` is only for verdict test")
    if len(note) > MAX_NOTE_CHARS:
        found.append(f"`note` has more than {MAX_NOTE_CHARS} characters")
    loose = LOOSER.search(note)
    if loose:
        found.append(f"the note must not weaken the goal or a case: {loose[0]!r}")
    if len(tests) > MAX_TESTS:
        found.append(f"at most {MAX_TESTS} old tests")
    for entry in tests:
        found += test_problems(backlog, task, entry)
    paths = [str(entry["path"]) for entry in tests if isinstance(entry, dict) and "path" in entry]
    if len(set(paths)) != len(paths) or len(set(map(str, edits))) != len(edits):
        found.append("the same file is listed twice")
    for path in map(str, edits):
        found += edit_problems(backlog, task, path)
    if len(tool.allowed_paths(task)) + len(edits) > tool.MAX_FILES:
        found.append(f"a card may change at most {tool.MAX_FILES} files")
    if not found and task["state"] == "ready" and not reopens(plan):
        try:
            backlog.pack(copy.deepcopy(task) | repaired(task, stage, plan))
        except BacklogError as error:
            found.append(f"implementer prompt: {error}")
    return found


def reopens(plan: dict[str, Any]) -> bool:
    """A wrong frozen test, or an old test that must change, needs a new RED test."""
    return plan["verdict"] == "test" or bool(plan.get("tests"))


def judge(backlog: Backlog, task: Task, stage: str) -> list[str]:
    problem = refusal(backlog, task, stage)
    if problem:
        return [problem]
    outside = [p for p in tool.changed_files(backlog.root) if p != proposal_path(task)]
    if outside:
        return ["only the proposal may be written, not: " + ", ".join(outside)]
    try:
        plan = read_proposal(backlog, task)
    except BacklogError as error:
        return [str(error)]
    return content_problems(backlog, task, stage, plan)


# ------------------------------------------------------------------ apply
def apply(backlog: Backlog, task: Task, stage: str) -> str:
    problems = judge(backlog, task, stage)
    if problems:
        raise BacklogError("\n".join(problems))
    plan, task_id = read_proposal(backlog, task), str(task["id"])
    (backlog.root / proposal_path(task)).unlink()
    if plan["verdict"] == "none":
        return f"REPAIR: none\nREASON: {plan['reason']}"
    fields = repaired(task, stage, plan)
    state = str(task["state"])
    if state == "ready" and reopens(plan):
        red.reopen(backlog, task)
        state = "needs_red"
    model = backlog.spec / "model/backlog.yaml"
    text = {key: json.dumps(value, ensure_ascii=False) for key, value in fields.items()}
    model.write_text(
        red.updated_model(model.read_text("utf-8"), task_id, {"state": state} | text, drop=()),
        encoding="utf-8",
    )
    fresh = Backlog(backlog.root)
    new = fresh.task(task_id)
    if any(new.get(key) != task.get(key) for key in ("goal", "cases", "test", "depends_on")):
        raise BacklogError("the repair changed the goal, the cases, the test or the dependencies")
    problems = fresh.problems()
    if problems:
        raise BacklogError("\n".join(problems))
    tool.render(fresh, check=False)
    return f"REPAIR: {plan['verdict']}\nSTATE: {state}\nREASON: {plan['reason']}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("next")
    for name in ("pack", "check", "apply"):
        command = commands.add_parser(name)
        command.add_argument("task")
        command.add_argument("stage", choices=STAGES)
    commands.choices["pack"].add_argument("reports", nargs="*", type=Path)
    args = parser.parse_args(argv)
    try:
        backlog = Backlog(args.repo_root.resolve())
        if args.command == "next":
            for task in waiting(backlog):
                print(f"{task['id']} #{task['issue']} {task['title']}")
            return 0
        task = backlog.task(args.task)
        if args.command == "pack":
            print(pack(backlog, task, args.stage, args.reports))
        elif args.command == "apply":
            print(apply(backlog, task, args.stage))
        else:
            problems = judge(backlog, task, args.stage)
            print(f"STATUS: {'FAILED' if problems else 'EXECUTED'}")
            print(f"TASK: {task['id']} (card repair, {args.stage})")
            print("PROBLEMS:", *([f"- {text}" for text in problems] or ["- none"]), sep="\n")
            return 1 if problems else 0
    except BacklogError as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
