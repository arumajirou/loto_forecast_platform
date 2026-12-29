"""Turn attempts into a comparison with the baseline mode, problem by problem."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from statistics import fmean
from typing import Any

from .wording import language_of

Record = dict[str, Any]
RESAMPLES = 2000
FEW_PROBLEMS = 30


def _by_problem(records: list[Record]) -> dict[str, dict[str, list[Record]]]:
    table: dict[str, dict[str, list[Record]]] = defaultdict(lambda: defaultdict(list))
    for record in records:
        table[record["mode"]][record["problem"]].append(record)
    return table


def _interval(values: list[float]) -> tuple[float, float]:
    values.sort()
    return values[int(len(values) * 0.025)], values[int(len(values) * 0.975) - 1]


def _languages(records: list[Record]) -> dict[str, float]:
    """Share of the attempts per language, most frequent first. The stored text is judged again;
    only records that were published without their text rely on the stored name."""
    texts = [r.get("thinking") or r.get("reply", "") for r in records]
    found = Counter(
        language_of(text) if text else r.get("language") or language_of("")
        for text, r in zip(texts, records, strict=True)
    )
    return {name: count / len(records) for name, count in found.most_common()}


def language_text(shares: dict[str, float]) -> str:
    return "、".join(f"{name}{share:.0%}" for name, share in list(shares.items())[:2])


def compare(mode: dict[str, list[Record]], base: dict[str, list[Record]]) -> Record | None:
    """Only problems both modes attempted count. Resampling is over problems, because repeats
    of one problem are not independent. A failed attempt keeps its time."""
    shared = sorted(set(mode) & set(base))
    if not shared:
        return None
    rows = [
        (
            fmean(r["correct"] for r in mode[p]),
            fmean(r["correct"] for r in base[p]),
            fmean(r["seconds"] for r in mode[p]),
            fmean(r["seconds"] for r in base[p]),
        )
        for p in shared
    ]
    rng = random.Random(0)
    gains, ratios = [], []
    for _ in range(RESAMPLES):
        pick = rng.choices(rows, k=len(rows))
        gains.append(fmean(a - b for a, b, _, _ in pick))
        ratios.append(sum(t for *_, t, _ in pick) / max(1e-9, sum(t for *_, t in pick)))
    used = [r for p in shared for r in mode[p]]
    right = sum(r["correct"] for r in used)
    return {
        "problems": len(shared),
        "attempts": len(used),
        "accuracy": fmean(r[0] for r in rows),
        "accuracy_gain": fmean(a - b for a, b, _, _ in rows),
        "accuracy_gain_95": _interval(gains),
        "seconds": fmean(r[2] for r in rows),
        "time_ratio": sum(r[2] for r in rows) / max(1e-9, sum(r[3] for r in rows)),
        "time_ratio_95": _interval(ratios),
        "seconds_per_correct": sum(r["seconds"] for r in used) / right if right else None,
        "think_tokens": fmean(r["think_tokens"] for r in used),
        "output_tokens": fmean(r["output_tokens"] for r in used),
        "tokens_per_second": sum(r["output_tokens"] for r in used)
        / max(1e-9, sum(r["llm_seconds"] for r in used)),
        "prose": fmean(r["prose"] for r in used),
        "capped": sum(r["capped"] for r in used),
        "languages": _languages(used),
    }


def verdict(row: Record) -> str:
    low, high = row["accuracy_gain_95"]
    faster, slower = row["time_ratio_95"][1] < 1, row["time_ratio_95"][0] > 1
    speed = "速い" if faster else "遅い" if slower else "時間の差は不明"
    right = (
        "正答率が上がった" if low > 0 else "正答率が下がった" if high < 0 else "正答率の差は不明"
    )
    return f"{speed}、{right}"


def summarize(records: list[Record], baseline: str) -> Record:
    table = _by_problem(records)
    base = table.get(baseline, {})
    categories = sorted({r["category"] for r in records})
    result: Record = {"baseline": baseline, "modes": {}, "categories": {}}
    for mode, rows in table.items():
        if (total := compare(rows, base)) is None:
            continue
        result["modes"][mode] = total
        for category in categories:
            part = {p: r for p, r in rows.items() if r[0]["category"] == category}
            if (row := compare(part, base)) is not None:
                result["categories"].setdefault(category, {})[mode] = row
    return result


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = [header, ["---"] * len(header), *rows]
    return ["| " + " | ".join(line) + " |" for line in lines] + [""]


def markdown(summary: Record, titles: dict[str, str], meta: Record) -> str:
    base = summary["baseline"]
    if base not in summary["modes"]:
        return "# 思考方式の比較\n\n基準の方式の結果がまだありません。\n"
    count = summary["modes"][base]["problems"]
    out = ["# 思考方式の比較", ""]
    out += [
        f"モデル: {meta.get('model', '?')}、思考の深さ: {meta.get('effort', '?')}、"
        f"問題: {count}問、基準: {titles[base]}",
        "",
    ]
    if count < FEW_PROBLEMS:
        out += [f"問題が{count}問だけなので、正答率の差はまだ判断できません。", ""]
    rows = []
    for mode, r in summary["modes"].items():
        per = r["seconds_per_correct"]
        gain, ratio = r["accuracy_gain_95"], r["time_ratio_95"]
        same = mode == base
        rows.append(
            [
                f"{mode} {titles.get(mode, '')}",
                f"{r['problems']}",
                f"{r['accuracy']:.1%}",
                "基準"
                if same
                else f"{r['accuracy_gain'] * 100:+.1f} "
                f"({gain[0] * 100:+.1f}〜{gain[1] * 100:+.1f})",
                f"{r['seconds']:.1f}",
                "基準" if same else f"{r['time_ratio']:.2f} ({ratio[0]:.2f}〜{ratio[1]:.2f})",
                "-" if per is None else f"{per:.1f}",
                f"{r['think_tokens']:.0f}",
                f"{r['tokens_per_second']:.0f}",
                f"{r['prose']:.0%}",
                language_text(r["languages"]),
                f"{r['capped']}",
                "基準" if same else verdict(r),
            ]
        )
    out += _table(
        [
            "方式",
            "問題",
            "正答率",
            "差(ポイント、95%範囲)",
            "秒/回",
            "時間の比(95%範囲)",
            "正解1つの秒",
            "思考トークン",
            "トークン/秒",
            "文章の割合",
            "考えた言葉",
            "上限到達",
            "判定",
        ],
        rows,
    )
    out += [
        "時間の比は1より小さいほど速い。「文章の割合」が高い方式は、指示した書き方に従っていない。",
        "方式を多く比べるほど、偶然よく見えるものが混ざる。よかった方式は新しい問題でもう一度確かめる。",
        "",
    ]
    out += ["## 問題の種類ごと", "", "正答率 / 1回の秒数", ""]
    names = list(summary["modes"])
    out += _table(
        ["種類", *names],
        [
            [
                category,
                *(
                    f"{row[m]['accuracy']:.0%} / {row[m]['seconds']:.1f}" if m in row else "-"
                    for m in names
                ),
            ]
            for category, row in summary["categories"].items()
        ],
    )
    return "\n".join(out)
