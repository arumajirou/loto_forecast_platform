#!/usr/bin/env python3
"""Run mutmut against the mutation scope (spec 015, T-1501)."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Target:
    module: str
    tests: tuple[str, ...]


def parse_scope(text: str) -> list[Target]:
    targets: list[Target] = []
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        module, tests = parts[0], parts[1:]
        if ".." in module or not module.startswith("src/") or not module.endswith(".py"):
            raise ValueError(f"line {number}: invalid module path: {module}")
        if not tests:
            raise ValueError(f"line {number}: missing test paths")
        for test in tests:
            if ".." in test or not test.startswith("tests/") or not test.endswith(".py"):
                raise ValueError(f"line {number}: invalid test path: {test}")
        targets.append(Target(module, tuple(tests)))
    return targets


def summarize(stats: dict[str, Any]) -> dict[str, Any]:
    denominator = stats["total"] - stats["skipped"]
    if denominator <= 0:
        raise ValueError("no mutants to score: total - skipped <= 0")
    return {
        "killed": stats["killed"],
        "survived": stats["survived"],
        "timeout": stats["timeout"],
        "score": round((stats["killed"] + stats["timeout"]) / denominator, 4),
    }


def run_command(command: list[str], cwd: Path) -> int:
    try:
        return subprocess.run(command, cwd=cwd, stdout=sys.stderr, timeout=1200).returncode
    except subprocess.TimeoutExpired:
        return 124


def run_target(
    target: Target,
    repo_root: Path,
    runner: Callable[[list[str], Path], int],
    max_children: int,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        for folder in ("src", "tests", "scripts"):
            shutil.copytree(repo_root / folder, temp_path / folder)
        shutil.copy2(repo_root / "pyproject.toml", temp_path / "pyproject.toml")
        selection = "\n".join(f"    {test}" for test in target.tests)
        (temp_path / "setup.cfg").write_text(
            "[mutmut]\n"
            "source_paths = src\n"
            f"only_mutate = {target.module}\n"
            f"pytest_add_cli_args_test_selection =\n{selection}\n"
            "max_stack_depth = 8\n",
            encoding="utf-8",
        )
        prefix = [
            "uv",
            "run",
            "--frozen",
            "--project",
            str(repo_root),
            "--with",
            "mutmut==3.10.0",
            "mutmut",
        ]
        for command in (
            [*prefix, "run", "--max-children", str(max_children)],
            [*prefix, "export-cicd-stats"],
        ):
            exit_code = runner(command, temp_path)
            if exit_code != 0:
                raise RuntimeError(f"exit code {exit_code}")
        stats = json.loads(
            (temp_path / "mutants" / "mutmut-cicd-stats.json").read_text(encoding="utf-8")
        )
        return summarize(stats)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument("--max-children", type=int, default=4, choices=range(1, 9))
    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()
    failed = False
    for target in parse_scope(
        (repo_root / ".github" / "mutation-scope.txt").read_text(encoding="utf-8")
    ):
        try:
            metrics = run_target(target, repo_root, run_command, args.max_children)
        except (RuntimeError, ValueError, OSError) as exc:
            print(f"{target.module}: {exc}", file=sys.stderr)
            failed = True
            continue
        print(json.dumps({"module": target.module, "metrics": metrics}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
