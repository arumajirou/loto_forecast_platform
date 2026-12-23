#!/usr/bin/env python3
"""Validate and append evidence ledger lines (spec 014, T-1404).

Schema: specs/005-latest-research-integration/pm/ledger-schema.md, public (sanitized) tier.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

KINDS = {
    "red",
    "green_attempt",
    "review",
    "runtime_certification",
    "evaluation",
    "judge",
    "gate",
}
STATUSES = {
    "PROPOSED",
    "EXECUTION_PENDING",
    "EXECUTED",
    "VERIFIED",
    "PARTIALLY_VERIFIED",
    "BLOCKED",
    "FAILED",
}
DECISIONS = {"ACCEPT", "REJECT"}
INDEPENDENT_KINDS = {"review", "judge"}
PRIVATE_PATHS = ("/home/", "/Users/", "\\Users\\")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _matches(pattern: str) -> Callable[[Any], bool]:
    compiled = re.compile(pattern, re.ASCII)
    return lambda value: isinstance(value, str) and compiled.fullmatch(value) is not None


def _one_of(allowed: set[str]) -> Callable[[Any], bool]:
    return lambda value: isinstance(value, str) and value in allowed


def _is_timestamp(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_text_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


Rule = tuple[Callable[[Any], bool], str]

REQUIRED: dict[str, Rule] = {
    "schema_version": (lambda value: _is_int(value) and value == 1, "must be 1"),
    "run_id": (
        _matches(r"\d{8}T\d{6}Z-T\d{4}-[0-9a-f]{6}"),
        "must look like 20261223T101500Z-T0603-a1b2c3",
    ),
    "ts_utc": (_is_timestamp, "must be an ISO-8601 timestamp"),
    "spec": (_is_text, "must be a non-empty string"),
    "task_id": (_matches(r"T-\d{4}"), "must look like T-0603"),
    "kind": (_one_of(KINDS), f"must be one of {sorted(KINDS)}"),
    "actor": (_is_text, "must be a non-empty string"),
    "base_sha": (_matches(r"[0-9a-f]{40}"), "must be 40 lowercase hex characters"),
    "head_sha": (_matches(r"[0-9a-f]{40}"), "must be 40 lowercase hex characters"),
    "command": (_is_text, "must be a non-empty string"),
    "exit_code": (_is_int, "must be an integer"),
    "status": (_one_of(STATUSES), f"must be one of {sorted(STATUSES)}"),
    "evidence_sha256": (_matches(r"[0-9a-f]{64}"), "must be 64 lowercase hex characters"),
}
OPTIONAL: dict[str, Rule] = {
    "test_hash_ok": (lambda value: isinstance(value, bool), "must be a boolean"),
    "changed_paths": (_is_text_list, "must be a list of strings"),
    "repairs": (lambda value: _is_int(value) and 0 <= value <= 5, "must be an integer 0..5"),
    "first_try_pass": (lambda value: isinstance(value, bool), "must be a boolean"),
    "peak_vram_bytes": (lambda value: _is_int(value) and value >= 0, "must be an integer >= 0"),
    "metrics": (lambda value: isinstance(value, dict), "must be an object"),
    "decision": (_one_of(DECISIONS), f"must be one of {sorted(DECISIONS)}"),
    "note": (lambda value: isinstance(value, str), "must be a string"),
    "implementer": (_is_text, "must be a non-empty string"),
}
RULES = REQUIRED | OPTIONAL
KIND_REQUIRED: dict[str, tuple[str, ...]] = {
    "green_attempt": ("test_hash_ok", "changed_paths", "repairs", "first_try_pass"),
    "review": ("test_hash_ok", "changed_paths", "implementer"),
    "judge": ("implementer", "decision"),
    "runtime_certification": ("peak_vram_bytes",),
    "evaluation": ("metrics",),
}


def _strings(value: Any) -> Iterator[str]:
    """Yield every string inside a JSON value, including object keys."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def validate_line(entry: dict[str, Any]) -> list[str]:
    if not isinstance(entry, dict):
        return ["entry: must be a JSON object"]

    kind = entry.get("kind")
    kind_fields = KIND_REQUIRED.get(kind, ()) if isinstance(kind, str) else ()
    errors = [f"{name}: missing" for name in (*REQUIRED, *kind_fields) if name not in entry]

    for name, value in entry.items():
        rule = RULES.get(name)
        if rule is None:
            errors.append(f"{name}: unknown field")
            continue
        is_valid, expectation = rule
        if not is_valid(value):
            errors.append(f"{name}: {expectation}")
        if any(private in text for text in _strings(value) for private in PRIVATE_PATHS):
            errors.append(f"{name}: contains a private home path")

    if (
        kind in INDEPENDENT_KINDS
        and "implementer" in entry
        and entry.get("actor") == entry["implementer"]
    ):
        errors.append("actor: must differ from implementer")
    return errors


def read_lines(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def append_line(path: Path, entry: dict[str, Any]) -> None:
    errors = validate_line(entry)
    if errors:
        raise ValueError("; ".join(errors))
    if any(existing.get("run_id") == entry["run_id"] for existing in read_lines(path)):
        raise ValueError(f"run_id: already present: {entry['run_id']}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry) + "\n")


def check_verified(entries: list[dict[str, Any]], task_id: str) -> bool:
    return any(
        entry.get("task_id") == task_id
        and entry.get("kind") in INDEPENDENT_KINDS
        and entry.get("status") == "VERIFIED"
        and bool(entry.get("implementer"))
        and entry.get("actor") != entry.get("implementer")
        for entry in entries
    )


def _validate_file(path: Path) -> int:
    if not path.exists():
        return 0
    invalid = False
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                errors = validate_line(json.loads(line))
            except json.JSONDecodeError as exc:
                errors = [f"invalid JSON: {exc}"]
            for error in errors:
                invalid = True
                print(f"{path}:{number}: {error}", file=sys.stderr)
    return 1 if invalid else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    validate = commands.add_parser("validate", help="check every line of a ledger")
    validate.add_argument("path", type=Path)
    append = commands.add_parser("append", help="append one valid entry")
    append.add_argument("path", type=Path)
    append.add_argument("--json", required=True, dest="payload")
    args = parser.parse_args(argv)

    if args.action == "validate":
        return _validate_file(args.path)
    try:
        append_line(args.path, json.loads(args.payload))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
