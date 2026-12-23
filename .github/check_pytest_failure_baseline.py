from __future__ import annotations

import argparse
import pathlib
import re
import subprocess
import sys


SUMMARY_PATTERN = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)", re.MULTILINE)


def read_baseline(path: pathlib.Path) -> set[str]:
    rows: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        if value in rows:
            raise RuntimeError(f"duplicate pytest baseline nodeid: {value}")
        rows.add(value)
    return rows


def parse_failures(output: str) -> set[str]:
    return {match.group(1) for match in SUMMARY_PATTERN.finditer(output)}


def parse_shard(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([1-9]\d*)/([1-9]\d*)", value)
    if match is None or int(match.group(1)) > int(match.group(2)):
        raise argparse.ArgumentTypeError(f"shard must look like 1/4, got {value!r}")
    return int(match.group(1)), int(match.group(2))


def discover_test_files(root: pathlib.Path) -> list[str]:
    """List the files pytest collects by default (test_*.py and *_test.py) under tests/."""
    return sorted(
        {
            path.relative_to(root).as_posix()
            for pattern in ("test_*.py", "*_test.py")
            for path in (root / "tests").rglob(pattern)
        }
    )


def select_shard(files: list[str], index: int, count: int) -> list[str]:
    """Deal files out in turn, so each file belongs to exactly one shard."""
    return files[index - 1 :: count]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=pathlib.Path, required=True)
    parser.add_argument("--shard", type=parse_shard, default=None, metavar="I/N")
    args = parser.parse_args()

    baseline = read_baseline(args.baseline)
    command = [sys.executable, "-m", "pytest", "-q"]
    expected = baseline
    if args.shard is not None:
        index, count = args.shard
        discovered = discover_test_files(pathlib.Path.cwd())
        files = select_shard(discovered, index, count)
        if not files:
            print("PYTEST_BASELINE_TOOL_ERROR=empty_shard", file=sys.stderr)
            return 2
        print(f"PYTEST_SHARD={index}/{count} files={len(files)}")
        # Collect the whole suite and deselect the other shards. Some modules only import
        # after earlier ones, and a file missing from the list runs everywhere, not nowhere.
        command += [f"--deselect={path}" for path in discovered if path not in set(files)]
        # Failures recorded for other shards are not "resolved" here.
        expected = {nodeid for nodeid in baseline if nodeid.split("::", 1)[0] in set(files)}
    proc = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
    )

    if proc.stdout:
        print(proc.stdout, end="")
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr)

    if proc.returncode == 0:
        current: set[str] = set()
    elif proc.returncode == 1:
        current = parse_failures(proc.stdout + "\n" + proc.stderr)
        if not current:
            print("PYTEST_BASELINE_TOOL_ERROR=unable_to_parse_failures", file=sys.stderr)
            return 2
    else:
        print(f"PYTEST_BASELINE_TOOL_ERROR=pytest_exit_{proc.returncode}", file=sys.stderr)
        return proc.returncode

    introduced = current - baseline
    resolved = expected - current
    inherited = current & baseline

    print(f"PYTEST_BASELINE={len(expected)}")
    print(f"PYTEST_CURRENT_FAILURES={len(current)}")
    print(f"PYTEST_INHERITED_FAILURES={len(inherited)}")
    print(f"PYTEST_RESOLVED_FAILURES={len(resolved)}")
    print(f"PYTEST_INTRODUCED_FAILURES={len(introduced)}")

    for nodeid in sorted(resolved):
        print(f"RESOLVED_PYTEST_FAILURE={nodeid}")
    for nodeid in sorted(introduced):
        print(f"NEW_PYTEST_FAILURE={nodeid}", file=sys.stderr)

    if introduced:
        print("PYTEST_BASELINE_GATE=FAIL", file=sys.stderr)
        return 1

    print("PYTEST_BASELINE_GATE=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
