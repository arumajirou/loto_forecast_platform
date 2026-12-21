#!/usr/bin/env python3
"""Fail CI only on dependency vulnerabilities that are not in the reviewed baseline.

Input is the JSON report of ``pip-audit -f json``. The baseline lists one
``<package> <vulnerability-id>`` pair per line (package names normalised to
lower case, ``#`` comments allowed). A missing or unreadable report fails closed.

Exit codes: 0 = no new vulnerabilities, 1 = new vulnerabilities found,
2 = report missing or invalid.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

Pair = tuple[str, str]


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def load_baseline(path: Path) -> set[Pair]:
    pairs: set[Pair] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 2:
            raise ValueError(f"invalid baseline line: {raw!r}")
        pairs.add((normalise(parts[0]), parts[1]))
    return pairs


def load_report(path: Path) -> set[Pair]:
    data = json.loads(path.read_text(encoding="utf-8"))
    dependencies = data["dependencies"] if isinstance(data, dict) else data
    found: set[Pair] = set()
    for dependency in dependencies:
        name = normalise(str(dependency["name"]))
        for vuln in dependency.get("vulns", []):
            found.add((name, str(vuln["id"])))
    return found


def format_baseline(pairs: set[Pair]) -> str:
    header = (
        "# Known dependency vulnerabilities accepted as of the last review.\n"
        "# Format: <package> <vulnerability-id>. Regenerate with --write-baseline.\n"
        "# New entries need a reason in the PR description; fixing removes them.\n"
    )
    return header + "".join(f"{name} {vuln_id}\n" for name, vuln_id in sorted(pairs))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--audit-json", type=Path, required=True)
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)

    try:
        found = load_report(args.audit_json)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"pip-audit report missing or invalid: {exc}", file=sys.stderr)
        return 2

    if args.write_baseline:
        args.baseline.write_text(format_baseline(found), encoding="utf-8")
        print(f"wrote {len(found)} entries to {args.baseline}")
        return 0

    baseline = load_baseline(args.baseline)
    new = sorted(found - baseline)
    resolved = sorted(baseline - found)
    print(f"known={len(found & baseline)} new={len(new)} resolved={len(resolved)}")
    for name, vuln_id in resolved:
        print(f"RESOLVED {name} {vuln_id} (remove from baseline)")
    for name, vuln_id in new:
        print(f"NEW {name} {vuln_id}", file=sys.stderr)
    return 1 if new else 0


if __name__ == "__main__":
    raise SystemExit(main())
