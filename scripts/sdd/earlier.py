#!/usr/bin/env python3
"""Find out early when a card breaks tests that passed before it (spec 020).

card TASK    run the tests of all finished cards, and the old tests that name the changed files
full COMMIT  run every test and compare the failures with the code at COMMIT

A failure counts only when it happens twice here and not in a clean copy of the older commit, so
no list of known failures is needed. The tests get no database address, no GPU and no downloads.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.sdd import backlog as tool  # noqa: E402
from scripts.sdd import red  # noqa: E402
from scripts.sdd.backlog import Backlog, BacklogError, Task, as_list  # noqa: E402

MAX_WORKERS = 8
CHUNK = 8  # files per pytest process; small enough that a slow file does not hold up the rest
CHUNK_SECONDS = 900
PRIVATE = re.compile(r"DSN|^PG|POSTGRES|DATABASE_URL")
MAX_SHOWN = 20
Failures = dict[str, str]  # "file::test" -> last line of the message


def clean_environment(root: Path) -> dict[str, str]:
    kept = {name: value for name, value in os.environ.items() if not PRIVATE.search(name)}
    return {
        **kept,
        "PYTHONPATH": f"{root / 'src'}{os.pathsep}{root}",
        "CUDA_VISIBLE_DEVICES": "",
        "HF_HUB_OFFLINE": "1",
    }


def run_files(root: Path, files: list[str]) -> tuple[Failures, list[str]]:
    """Failing tests of one pytest process, and the files it could not judge in time."""
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.xml"
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        command += ["--continue-on-collection-errors", f"--junitxml={report}", *files]
        try:
            done = subprocess.run(
                command,
                cwd=root,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=CHUNK_SECONDS,
                env=clean_environment(root),
            )
        except subprocess.TimeoutExpired:
            return {}, files
        if not report.is_file():
            raise BacklogError(f"pytest gave no report:\n{done.stdout[-2000:]}")
        by_module = {name.removesuffix(".py").replace("/", "."): name for name in files}
        found: Failures = {}
        for case in ET.parse(report).iter("testcase"):
            problem = next((item for item in case if item.tag in ("failure", "error")), None)
            if problem is None:
                continue
            # A file that does not load has an empty class name and its module as the test name.
            place, name = str(case.get("classname") or case.get("name")), str(case.get("name"))
            module = next((m for m in by_module if place == m or place.startswith(m + ".")), "")
            message = str(problem.get("message") or problem.text or "").strip().splitlines()
            test = "(does not load)" if place == name else name
            found[f"{by_module.get(module, place)}::{test}"] = (message or [""])[0][:200]
    return found, []


def failures(root: Path, files: list[str]) -> tuple[Failures, list[str]]:
    count = -(-len(files) // CHUNK)  # neighbours are often slow together, so deal them out
    chunks = [files[start::count] for start in range(count)]
    workers = max(1, min(MAX_WORKERS, (os.cpu_count() or 1) // 2, count))
    with ThreadPoolExecutor(workers) as pool:
        parts = list(pool.map(lambda chunk: run_files(root, chunk), chunks))
    return (
        {name: text for found, _ in parts for name, text in found.items()},
        [name for _, late in parts for name in late],
    )


def new_failures(root: Path, files: list[str], commit: str) -> tuple[Failures, int, list[str]]:
    """Failures that `commit` does not have, the number of those it has, and unjudged files."""
    if not files:
        return {}, 0, []
    found, late = failures(root, files)
    if not found:
        return {}, 0, late
    again = sorted({name.split("::")[0] for name in found})
    # A second run alone removes failures that came only from running next to other tests.
    second, slow = failures(root, again)
    found = {name: text for name, text in second.items() if name in found}
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "before"
        for command in (
            ["git", "clone", "-q", "--shared", "--no-checkout", str(root), str(copy)],
            ["git", "-C", str(copy), "checkout", "-q", "--detach", commit],
        ):
            subprocess.run(command, check=True, capture_output=True)
        before, slower = failures(copy, [name for name in again if (copy / name).is_file()])
    unloadable = {name.split("::")[0] for name in before if name.endswith("(does not load)")}
    new = {
        name: text
        for name, text in found.items()
        if name not in before and name.split("::")[0] not in unloadable
    }
    return new, len(found) - len(new), sorted({*late, *slow, *slower})


def earlier_tests(backlog: Backlog, task: Task) -> list[str]:
    own = set(backlog.frozen_tests(task))
    wanted: set[str] = set()
    for other in backlog.tasks:
        if other["state"] == "done" and other.get("test"):
            wanted |= {str(other["test"]), *as_list(other, "updates_tests")}
    changed = [name for name in tool.changed_files(backlog.root) if name.startswith("src/")]
    if changed:
        wanted |= set(red.related_tests(backlog.root, changed))
        wanted |= set(red.importing_tests(backlog.root, changed))
    return sorted(name for name in wanted - own if (backlog.root / name).is_file())


def every_test(root: Path) -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "-z", "tests"], cwd=root, check=True, capture_output=True, text=True
    ).stdout
    names = [name for name in listed.split("\0") if name]
    return [name for name in names if re.fullmatch(r"test_.*\.py|.*_test\.py", Path(name).name)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("card").add_argument("task")
    commands.add_parser("full").add_argument("commit")
    args = parser.parse_args(argv)
    root = args.repo_root.resolve()
    try:
        if args.command == "card":
            backlog = Backlog(root)
            files, commit = earlier_tests(backlog, backlog.task(args.task)), "HEAD"
        else:
            files, commit = every_test(root), args.commit
        new, known, late = new_failures(root, files, commit)
    except (BacklogError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 2
    print(f"EARLIER_TESTS: files={len(files)} new_failures={len(new)} known_failures={known}")
    for name in late:
        print(f"NOT_JUDGED: {name} (longer than {CHUNK_SECONDS} s)")
    if not new:
        return 0
    for name, text in sorted(new.items())[:MAX_SHOWN]:
        print(f"BROKEN: {name}: {text}")
    broken = sorted({name.split("::")[0] for name in new})
    print(f"COMMAND: pytest -q {' '.join(broken)}")
    if args.command == "card":
        print(
            "These older tests passed before this change. Do not edit them. Change the\n"
            "product code so that they and the card's test pass. If no code can pass both,\n"
            "say which old test contradicts which case of the card in your last message."
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
