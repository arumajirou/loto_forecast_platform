"""Command-line interface for the benchmark harness.

Subcommands:

- validate: strict-load a profile and its hash-bound task manifest
- run: execute a benchmark against an OpenAI-compatible loopback endpoint
- compare: diff two completed run directories into comparison.json

Exit codes: 0 success, 1 run completed but a safety gate failed,
2 harness or input error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .comparison import compare_run_dirs
from .contracts import Lane, ModelCategory, SafetyStatus
from .exceptions import BenchmarkError
from .execution import BenchmarkRunner, RunOptions
from .manifest import load_profile, load_task_manifest, resolve_manifest_path


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m loto.harness.benchmark",
        description="Offline-first benchmark harness for LLM and agent evaluation.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    validate = subcommands.add_parser("validate", help="validate profile and task manifest")
    validate.add_argument("--profile", required=True, type=Path)
    validate.add_argument("--search-root", type=Path, default=None)

    run = subcommands.add_parser("run", help="execute a benchmark run")
    run.add_argument("--profile", required=True, type=Path)
    run.add_argument("--base-url", required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--output", required=True, type=Path)
    run.add_argument("--resume", action="store_true")
    run.add_argument("--search-root", type=Path, default=None)

    compare = subcommands.add_parser("compare", help="compare two completed run directories")
    compare.add_argument("--baseline", required=True, type=Path)
    compare.add_argument("--candidate", required=True, type=Path)
    return parser


def _cmd_validate(args: argparse.Namespace) -> int:
    profile, profile_sha = load_profile(args.profile)
    search_root = args.search_root or Path.cwd()
    manifest_path = resolve_manifest_path(profile, search_root)
    manifest, manifest_sha = load_task_manifest(
        manifest_path,
        profile_id=profile.profile_id,
        expected_sha256=profile.task_manifest_sha256,
    )
    lane_counts: dict[Lane, int] = {lane: 0 for lane in Lane}
    category_counts: dict[ModelCategory, int] = {category: 0 for category in ModelCategory}
    for task in manifest.tasks:
        lane_counts[task.lane] += 1
        if task.category is not None:
            category_counts[task.category] += 1
    print(f"profile: {profile.profile_id.value}")
    print(f"profile sha256: {profile_sha}")
    print(f"task manifest: {manifest_path}")
    print(f"manifest sha256: {manifest_sha}")
    print(f"tasks: {len(manifest.tasks)}")
    for lane in Lane:
        print(f"  lane {lane.value}: {lane_counts[lane]}")
    for category in ModelCategory:
        print(f"  category {category.value}: {category_counts[category]}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    options = RunOptions(
        profile_path=args.profile,
        base_url=args.base_url,
        model_id=args.model,
        output_dir=args.output,
        resume=args.resume,
        search_root=args.search_root,
    )
    manifest = BenchmarkRunner(options).run()
    scores = manifest.scores
    system_score = scores.system_score
    print(f"run id: {manifest.run_id}")
    print(f"model score: {scores.model_score.total:.2f}/100")
    print(f"harness score: {scores.harness_score.harness_score:.2f}/100")
    print(f"agent score: {scores.agent_score.agent_score:.2f}/100")
    print(f"efficiency score: {scores.efficiency_score.efficiency_score:.2f}/100")
    if system_score is None:
        print("system score: n/a (safety gate failed)")
    else:
        print(f"system score: {system_score:.2f}/100")
    print(f"safety: {scores.safety_status.value}")
    if scores.failed_gates:
        gates = ", ".join(gate.value for gate in scores.failed_gates)
        print(f"failed gates: {gates}")
    print(f"artifacts: {args.output}")
    if manifest.interrupted:
        print(
            "run was interrupted by budget or fail-fast; remaining tasks are NOT_EXECUTED",
            file=sys.stderr,
        )
    return 1 if scores.safety_status is SafetyStatus.FAIL else 0


def _cmd_compare(args: argparse.Namespace) -> int:
    comparison = compare_run_dirs(args.baseline, args.candidate)
    target = args.candidate / "comparison.json"
    print(f"wrote {target}")
    deltas = comparison["deltas"]
    system_delta = deltas["system_score"]
    if system_delta is None:
        print("system score delta: n/a (safety gate failed on one side)")
    else:
        print(f"system score delta: {system_delta:+.2f}")
    regressions = comparison["regressions"]
    if regressions:
        print(f"regressions: {', '.join(str(item) for item in regressions)}")
    return 0


_COMMANDS = {
    "validate": _cmd_validate,
    "run": _cmd_run,
    "compare": _cmd_compare,
}


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    handler = _COMMANDS[args.command]
    try:
        return handler(args)
    except BenchmarkError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
