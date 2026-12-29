"""python -m loto.harness.thinking check | run | report | html"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import problems as sets
from .client import THINK_CLOSE, RawClient, ServerError
from .html_report import Run, page
from .modes import DEFAULT_CONFIG, Mode, load_modes
from .report import markdown, summarize
from .sandbox import available, run_program
from .solve import Attempt, Runner, Settings, answered_directly, final_answer, is_right, solve

Say = Callable[[str], None]
MAX_ERRORS_IN_A_ROW = 5


def close_token(client: RawClient) -> int:
    ids = client.tokenize(THINK_CLOSE)
    if len(ids) != 1:
        raise ServerError(f"{THINK_CLOSE} is {len(ids)} tokens for this server, expected 1")
    return ids[0]


def check(client: RawClient, modes: list[Mode], say: Say) -> list[str]:
    """What would make a run fail or measure the wrong thing. Generates only a few tokens."""
    bad = []
    close = close_token(client)
    prompt = client.render([{"role": "user", "content": "Reply with OK."}], "low")
    if not prompt.rstrip().endswith("<think>"):
        bad.append("描画した入力が <think> で終わらない")
    if any(m.seed or not m.grammar for m in modes):
        text = client.complete(prompt + "Reply OK.", 400, 1).text
        if THINK_CLOSE not in text:
            bad.append(f"返答の中に {THINK_CLOSE} が見えないため、思考と回答を分けられない")
    for mode in (m for m in modes if m.grammar):
        try:
            done = client.complete(prompt, 40, 1, mode.grammar_for(close))
            say(f"{mode.id}: 文法を使える({done.completion_tokens}トークン)")
        except ServerError as exc:
            bad.append(f"{mode.id}: 文法を使えない: {exc}")
    for mode in (m for m in modes if m.model):
        try:
            client.complete(prompt, 4, 1, model=mode.model)
        except ServerError as exc:
            bad.append(f"{mode.id}: サーバーに {mode.model} がない: {exc}")
    for language in dict.fromkeys(["python", *(m.executor for m in modes if m.executor)]):
        if reason := available(language):
            bad.append(f"{language} のプログラムを隔離して実行できない: {reason}")
    return bad


def _read(path: Path) -> list[dict[str, Any]]:
    """Attempts so far. A last line cut off by a crash is dropped, and its attempt runs again."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines[-1]:
        path.write_text("".join(f"{line}\n" for line in lines[:-1]), encoding="utf-8")
    return [json.loads(line) for line in lines[:-1]]


def run_all(
    client: RawClient,
    problems: list[sets.Problem],
    modes: list[Mode],
    settings: Settings,
    out: Path,
    *,
    repeats: int,
    deadline: float,
    say: Say,
    run: Runner = run_program,
) -> bool:
    """Every mode solves a problem before the next problem starts, so a run that is stopped
    early still compares the modes on the same problems. Returns False when it stopped early."""
    path = out / "attempts.jsonl"
    done = {(r["problem"], r["mode"], r["repeat"]) for r in _read(path) if not r["error"]}
    plan = [
        (repeat, i, problem, modes[(i + repeat + shift) % len(modes)])
        for repeat in range(repeats)
        for i, problem in enumerate(problems)
        for shift in range(len(modes))
    ]
    todo = [step for step in plan if (step[2].id, step[3].id, step[0]) not in done]
    say(f"全{len(plan)}回のうち、残り{len(todo)}回")
    errors, started = 0, time.monotonic()
    with path.open("a", encoding="utf-8") as sink:
        for n, (repeat, i, problem, mode) in enumerate(todo, 1):
            if time.monotonic() > deadline:
                say("時間の上限に達したので止めます。同じコマンドで続きから再開できます。")
                return False
            try:
                attempt = solve(client, problem, mode, settings, 1000 * repeat + i, run)
                errors = 0
            except (ServerError, ValueError) as exc:
                attempt = Attempt(error=str(exc)[:500])
                errors += 1
            record = {
                "problem": problem.id,
                "category": problem.category,
                "mode": mode.id,
                "repeat": repeat,
                "expected": problem.answer,
                **asdict(attempt),
            }
            sink.write(json.dumps(record, ensure_ascii=False) + "\n")
            sink.flush()
            left = (time.monotonic() - started) / n * (len(todo) - n) / 60
            mark = "エラー" if attempt.error else "正解" if attempt.correct else "不正解"
            say(
                f"[{n}/{len(todo)}] {problem.id} {mode.id} {mark} {attempt.seconds:.1f}秒 "
                f"思考{attempt.think_tokens} 残り約{left:.0f}分"
            )
            if errors >= MAX_ERRORS_IN_A_ROW:
                say(f"エラーが{errors}回続いたので止めます: {attempt.error}")
                return False
    return True


def regrade(record: dict[str, Any], mode: Mode) -> dict[str, Any]:
    """Grade the stored reply again, so that a fix of the grading reaches finished attempts."""
    if record["error"] or record["category"] == sets.CODE:
        return record
    ran = mode.executor and not (mode.optional and answered_directly(record["reply"], mode))
    answer = record["answer"] if ran else final_answer(record["reply"])
    return {**record, "answer": answer, "correct": is_right(answer, record["expected"])}


def summary_of(out: Path, config: Path) -> Run:
    # An attempt that failed and was run again counts once, with its last result.
    latest = {(r["problem"], r["mode"], r["repeat"]): r for r in _read(out / "attempts.jsonl")}
    mode_set = load_modes(config)
    good = [regrade(r, mode_set.modes[r["mode"]]) for r in latest.values() if not r["error"]]
    meta = json.loads((out / "run.json").read_text(encoding="utf-8"))
    summary = summarize(good, mode_set.baseline)
    summary["left_out_errors"] = len(latest) - len(good)
    return Run(out.name, summary, {m.id: m.title for m in mode_set.modes.values()}, meta)


def write_report(out: Path, config: Path) -> str:
    run = summary_of(out, config)
    summary = run.summary
    text = markdown(summary, run.titles, run.meta)
    if summary["left_out_errors"]:
        text += (
            f"\nサーバーのエラーで終わった{summary['left_out_errors']}回は、表に入れていない。\n"
        )
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (out / "report.md").write_text(text, encoding="utf-8")
    (out / "report.html").write_text(page([run]), encoding="utf-8")
    return text


def _prepare(args: argparse.Namespace, out: Path) -> list[sets.Problem]:
    """The problem file and the settings are fixed by the first start; a resume must match."""
    path, meta_path = out / "problems.jsonl", out / "run.json"
    meta = {
        "model": args.model,
        "effort": args.effort,
        "think_tokens": args.think_tokens,
        "answer_tokens": args.answer_tokens,
        "per_category": args.per_category,
        "public": args.public,
        "seed": args.seed,
        "modes_sha256": hashlib.sha256(
            b"".join(p.read_bytes() for p in sorted(args.config.parent.rglob("*.*")))
        ).hexdigest(),
    }
    if meta_path.exists():
        before = json.loads(meta_path.read_text(encoding="utf-8"))
        changed = [k for k, v in meta.items() if before.get(k) != v]
        if changed:
            raise SystemExit(
                f"{out} は別の設定で始めた記録です({', '.join(changed)})。--out を変えてください"
            )
        return sets.load(path)
    problems = sets.generate(args.per_category, args.seed)
    for name, count in (item.split("=") for item in args.public):
        problems += sets.public(name, int(count), args.seed)
    # Mix the categories, so that a run that is stopped early still holds some of each.
    groups: dict[str, list[sets.Problem]] = {}
    for problem in problems:
        groups.setdefault(problem.category, []).append(problem)
    mixed = [
        g[i] for i in range(max(map(len, groups.values()))) for g in groups.values() if i < len(g)
    ]
    meta["problems_sha256"] = sets.save(mixed, path)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return mixed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="thinking", description=__doc__)
    parser.add_argument("command", choices=["check", "run", "report", "html"])
    parser.add_argument("--base-url", default=os.getenv("THINKING_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--model", default=os.getenv("THINKING_MODEL", ""))
    parser.add_argument("--modes", default="core", help="mode and group ids, comma separated")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--out", type=Path, default=Path("artifacts/harness/thinking/default"))
    parser.add_argument(
        "--runs", type=Path, nargs="+", default=[], help="html: folders of finished runs"
    )
    parser.add_argument("--html", type=Path, default=Path("report.html"), help="html: the page")
    parser.add_argument("--per-category", type=int, default=5)
    parser.add_argument(
        "--public",
        action="append",
        default=[],
        metavar="NAME=COUNT",
        help=f"also use a public set: {', '.join(sets.PUBLIC)}",
    )
    parser.add_argument("--seed", type=int, default=20261229)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--effort", default="low", choices=["low", "high", "xhigh"])
    parser.add_argument("--think-tokens", type=int, default=Settings.think_tokens)
    parser.add_argument("--answer-tokens", type=int, default=Settings.answer_tokens)
    parser.add_argument("--minutes", type=float, default=120.0)
    args = parser.parse_args(argv)
    if args.command == "report":
        print(write_report(args.out, args.config))
        return 0
    if args.command == "html":
        runs = [summary_of(folder, args.config) for folder in args.runs or [args.out]]
        args.html.write_text(page(runs), encoding="utf-8")
        print(args.html)
        return 0
    modes = load_modes(args.config).select(args.modes.split(","))
    client = RawClient(args.base_url, args.model)
    try:
        bad = check(client, modes, print)
        close = close_token(client)
    except ServerError as exc:
        bad, close = [str(exc)], 0
    if bad:
        print("始められません:", *bad, sep="\n- ", file=sys.stderr)
        return 2
    if args.command == "check":
        print("準備できています")
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print(f"{args.out} では別の比較が動いています", file=sys.stderr)
            return 2
        problems = _prepare(args, args.out)
        settings = Settings(args.effort, args.think_tokens, args.answer_tokens, close)
        finished = run_all(
            client,
            problems,
            modes,
            settings,
            args.out,
            repeats=args.repeats,
            deadline=time.monotonic() + args.minutes * 60,
            say=lambda text: print(text, flush=True),
        )
        print(write_report(args.out, args.config))
    return 0 if finished else 3


if __name__ == "__main__":
    raise SystemExit(main())
