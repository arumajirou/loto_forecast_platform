#!/usr/bin/env python3
"""Live progress of the thinking-mode comparison. It only reads the records of the runs.

python3 thinking_progress.py REPOSITORY [--once]     (Ctrl+C ends the display, not the run)
"""

from __future__ import annotations

import json
import sys
import time
import tomllib
import unicodedata
from pathlib import Path
from typing import Any

EVERY_SECONDS = 3
QUIET_SECONDS = 180  # one attempt takes well under this, so a longer silence means it stopped


def read(path: Path) -> list[dict[str, Any]]:
    """The last result of each attempt; a line that is still being written is left out."""
    lines = path.read_text(encoding="utf-8").split("\n")[:-1]
    rows = [json.loads(line) for line in lines]
    return list({(r["problem"], r["mode"], r["repeat"]): r for r in rows}.values())


def pad(text: str, width: int) -> str:
    used = sum(2 if unicodedata.east_asian_width(c) in "WFA" else 1 for c in text)
    return text + " " * max(0, width - used)


def bar(done: int, total: int, width: int = 30) -> str:
    full = width * done // total if total else 0
    return "[" + "#" * full + "-" * (width - full) + "]"


def screen(root: Path, now: float) -> str:
    runs = sorted(
        (root / "artifacts/harness/thinking").glob("*/attempts.jsonl"),
        key=lambda p: p.stat().st_mtime,
    )
    if not runs:
        return "まだ記録がありません。測定が始まるのを待っています。"
    config = tomllib.loads((root / "configs/harness/thinking/modes.toml").read_text("utf-8"))
    titles = {m["id"]: m["title"] for m in config["mode"]}
    for row in config.get("language", []):
        titles[row["id"] + "a"] = row["title"] + "で考える"
        titles[row["id"] + "x"] = row["title"] + "を書いて実行"
        titles[row["id"] + "s"] = row["title"] + "+スキル"
    out = []
    for path in runs:
        rows = read(path)
        good = [r for r in rows if not r["error"]]
        problems = len((path.parent / "problems.jsonl").read_text("utf-8").splitlines())
        # Every mode solves a problem before the next one starts, so the modes seen are all
        # modes once the first problem is done.
        modes = sorted({r["mode"] for r in rows})
        total, done = problems * len(modes), len(good)
        percent = 100 * done / total if total else 0
        out.append(f"{pad(path.parent.name, 14)}{bar(done, total)} {done}/{total} ({percent:.0f}%)")
    out.append("")
    quiet = now - path.stat().st_mtime
    left = 0.0
    table = [pad("方式", 34) + pad("正解/済み", 12) + "平均秒"]
    for mode in modes:
        mine = [r for r in good if r["mode"] == mode]
        mean = sum(r["seconds"] for r in mine) / len(mine) if mine else 0.0
        left += mean * (problems - len(mine))
        right = f"{sum(r['correct'] for r in mine)}/{len(mine)}"
        table.append(pad(f"{mode} {titles.get(mode, '')}", 34) + pad(right, 12) + f"{mean:.1f}")
    if total and done >= total:
        state = "終わりました。次の測定が始まると自動で切り替わります。"
    elif quiet > QUIET_SECONDS:
        state = f"{quiet / 60:.0f}分間、新しい記録がありません。止まっている可能性があります。"
    else:
        state = f"残り約{left / 60:.0f}分(この測定だけの目安)"
    out += [f"{path.parent.name}: {state}", *table]
    if errors := len(rows) - len(good):
        out.append(f"サーバーのエラー: {errors}回")
    return "\n".join(out)


def main() -> None:
    root = Path(sys.argv[1]).expanduser()
    if "--once" in sys.argv:
        print(screen(root, time.time()))
        return
    try:
        while True:
            print(
                "\033[H\033[2J" + screen(root, time.time()), "\n\nCtrl+C で表示を終える", flush=True
            )
            time.sleep(EVERY_SECONDS)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
