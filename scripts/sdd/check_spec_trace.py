#!/usr/bin/env python3
"""Check that requirements, trace.csv, tests and test hashes of a spec agree (spec 014, T-1403)."""

from __future__ import annotations

import argparse
import csv
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REQUIREMENT_ROW = re.compile(r"^\| *(REQ-\d{3}) *\|", re.MULTILINE)
HASH_PREFIX = "sha256:"


@dataclass(frozen=True)
class Finding:
    code: str
    message: str


def _requirement_ids(spec_dir: Path) -> list[str]:
    text = (spec_dir / "requirements.md").read_text(encoding="utf-8")
    return list(dict.fromkeys(REQUIREMENT_ROW.findall(text)))


def _trace_rows(spec_dir: Path) -> list[tuple[str, str]]:
    path = spec_dir / "trace.csv"
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as stream:
        return [
            ((row.get("req_id") or "").strip(), (row.get("test") or "").strip())
            for row in csv.DictReader(stream)
        ]


def _hashed_files(spec_dir: Path) -> list[tuple[str, str]]:
    path = spec_dir / "tasks.yaml"
    if not path.is_file():
        return []
    document: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    pairs: list[tuple[str, str]] = []
    for task in document.get("tasks") or []:
        test_hash = task.get("test_hash")
        if isinstance(test_hash, dict):
            pairs.extend((str(name), str(digest)) for name, digest in test_hash.items())
    return list(dict.fromkeys(pairs))


def check_spec(spec_dir: Path, repo_root: Path) -> list[Finding]:
    findings: list[Finding] = []
    requirements = _requirement_ids(spec_dir)
    trace = _trace_rows(spec_dir)

    traced = {req_id for req_id, test in trace if test}
    for req_id in requirements:
        if req_id not in traced:
            findings.append(Finding("REQ_WITHOUT_TEST", f"{req_id} has no row in trace.csv"))
    for req_id in dict.fromkeys(req_id for req_id, _ in trace):
        if req_id not in requirements:
            findings.append(Finding("UNKNOWN_REQ", f"{req_id} is not in requirements.md"))

    sources: list[str] = []
    for name, expected in _hashed_files(spec_dir):
        path = repo_root / name
        if not path.is_file():
            findings.append(Finding("TEST_FILE_MISSING", f"{name} does not exist"))
            continue
        content = path.read_bytes()
        sources.append(content.decode("utf-8"))
        actual = HASH_PREFIX + hashlib.sha256(content).hexdigest()
        if actual != expected:
            findings.append(
                Finding("TEST_HASH_MISMATCH", f"{name} is {actual}, tasks.yaml has {expected}")
            )

    for test in dict.fromkeys(test for _, test in trace):
        if not test.startswith("test_"):
            continue
        definition = re.compile(rf"\bdef {re.escape(test)}\(")
        if not any(definition.search(source) for source in sources):
            findings.append(
                Finding("TEST_NOT_FOUND", f"{test} is not defined in the hashed test files")
            )
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("spec_dirs", type=Path, nargs="+", metavar="SPEC_DIR")
    args = parser.parse_args(argv)

    for spec_dir in args.spec_dirs:
        if not (spec_dir / "requirements.md").is_file():
            print(f"not a spec directory (no requirements.md): {spec_dir}", file=sys.stderr)
            return 2

    findings = [
        finding for spec_dir in args.spec_dirs for finding in check_spec(spec_dir, args.repo_root)
    ]
    for finding in findings:
        print(f"{finding.code}: {finding.message}")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
