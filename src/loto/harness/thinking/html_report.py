"""One HTML page for one or more runs, without scripts or files from elsewhere."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

from .report import FEW_PROBLEMS, Record, language_text, verdict

WIDTH, HEIGHT = 150, 26
STEPS = (0.5, 0.65, 0.8, 0.9, 1.0)  # lower ends of the darker heat map colours

CATEGORIES = {
    "calc": "計算",
    "trace": "手順の追跡",
    "logic": "論理",
    "gate": "条件の判定",
    "plan": "計画",
    "dates": "日付",
    "gsm8k": "文章題",
    "math500": "難しい数学",
    "code": "コード",
}

STYLE = """
:root{color-scheme:light;--page:#f9f9f9;--surface:#fff;--ink:#191919;--ink2:#666;--grid:#e7e7e7;
--axis:#c2c2c2;--mark:#257de0;--h0:#cce3fd;--h1:#9dc8f7;--h2:#6aabf1;--h3:#338ced;--h4:#2370cd;
--h5:#0f4a96;--low:#0b0b0b;--high:#fff}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme=light])){color-scheme:dark;
--page:#0b0b0b;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--axis:#474747;
--mark:#338ced;--h0:#0e3d7e;--h1:#1757ac;--h2:#2370cd;--h3:#338ced;--h4:#6aabf1;--h5:#9dc8f7;
--low:#fff;--high:#0b0b0b}}
:root[data-theme=dark]{color-scheme:dark;--page:#0b0b0b;--surface:#191919;--ink:#efefef;
--ink2:#9c9c9c;--grid:#303030;--axis:#474747;--mark:#338ced;--h0:#0e3d7e;--h1:#1757ac;--h2:#2370cd;
--h3:#338ced;--h4:#6aabf1;--h5:#9dc8f7;--low:#fff;--high:#0b0b0b}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);line-height:1.7;
font-family:system-ui,-apple-system,"Segoe UI","Hiragino Sans","Noto Sans JP",sans-serif}
main{max-width:1120px;margin:auto;padding:32px 16px 64px}
h1{font-size:1.6rem;margin:0 0 8px}h2{font-size:1.25rem;margin:40px 0 4px}h3{font-size:1rem}
section{background:var(--surface);border:1px solid var(--grid);border-radius:8px;
padding:4px 20px 20px;margin-top:24px}
section h2{margin-top:16px}.note{color:var(--ink2);margin:0 0 12px;max-width:75ch}
.wide{overflow-x:auto}table{border-collapse:collapse;font-size:.875rem;width:100%}
th,td{padding:4px 10px 4px 0;text-align:left;border-bottom:1px solid var(--grid);white-space:nowrap}
th{color:var(--ink2);font-weight:500;vertical-align:bottom}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
svg{display:block}.zero{stroke:var(--axis)}.range{stroke:var(--mark);stroke-width:2}
.dot{fill:var(--mark);stroke:var(--surface);stroke-width:2}
.heat{border-collapse:separate;border-spacing:2px;width:auto}
.heat td.c{text-align:center;border:0;border-radius:4px;padding:4px 10px;
font-variant-numeric:tabular-nums}
.low{color:var(--low)}.high{color:var(--high)}
summary{cursor:pointer;margin-top:16px}
"""


@dataclass(frozen=True)
class Run:
    name: str
    summary: Record
    titles: dict[str, str]
    meta: Record


def _interval(value: float, ends: tuple[float, float], low: float, high: float, mid: float) -> str:
    """A dot with its 95% range, on a scale with a line at the baseline."""

    def x(v: float) -> float:
        return 8 + (WIDTH - 16) * (min(max(v, low), high) - low) / (high - low)

    y = HEIGHT / 2
    return (
        f'<svg width="{WIDTH}" height="{HEIGHT}" aria-hidden="true">'
        f'<line class="zero" x1="{x(mid):.1f}" x2="{x(mid):.1f}" y1="0" y2="{HEIGHT}"/>'
        f'<line class="range" x1="{x(ends[0]):.1f}" x2="{x(ends[1]):.1f}" y1="{y}" y2="{y}"/>'
        f'<circle class="dot" cx="{x(value):.1f}" cy="{y}" r="5"/></svg>'
    )


def _chart(run: Run) -> str:
    modes, base = run.summary["modes"], run.summary["baseline"]
    order = sorted(modes, key=lambda m: (-modes[m]["accuracy"], modes[m]["seconds"]))
    others = [modes[m] for m in modes if m != base]
    worst = min([-0.1, *(r["accuracy_gain_95"][0] for r in others)])
    best = max([0.1, *(r["accuracy_gain_95"][1] for r in others)])
    slowest = max([1.5, *(r["time_ratio_95"][1] for r in others)])
    # One very slow mode must not flatten the rest; its range is cut at the edge.
    slowest = min(slowest, 3.0)
    rows = []
    for mode in order:
        r, title = modes[mode], escape(run.titles.get(mode, mode))
        gain, ratio = r["accuracy_gain_95"], r["time_ratio_95"]
        if mode == base:
            marks = '<td class="n">基準</td><td></td><td class="n">基準</td><td></td><td>基準</td>'
        else:
            gain_text = (
                f"{r['accuracy_gain'] * 100:+.1f}ポイント"
                f"(95%範囲 {gain[0] * 100:+.1f}〜{gain[1] * 100:+.1f})"
            )
            ratio_text = f"{r['time_ratio']:.2f}倍(95%範囲 {ratio[0]:.2f}〜{ratio[1]:.2f})"
            marks = (
                f'<td class="n">{r["accuracy_gain"] * 100:+.1f}</td>'
                f'<td title="{gain_text}">'
                f"{_interval(r['accuracy_gain'], gain, worst, best, 0)}</td>"
                f'<td class="n">{r["time_ratio"]:.2f}倍</td>'
                f'<td title="{ratio_text}">{_interval(r["time_ratio"], ratio, 0, slowest, 1)}</td>'
                f"<td>{verdict(r)}</td>"
            )
        rows.append(
            f'<tr><td>{title}</td><td class="n">{r["accuracy"]:.1%}</td>'
            f'<td class="n">{r["seconds"]:.1f}秒</td>{marks}</tr>'
        )
    head = (
        '<tr><th>方式</th><th class="n">正答率</th><th class="n">1回の時間</th>'
        '<th class="n">正答率の差</th><th>← 下がった | 上がった →</th>'
        '<th class="n">時間</th><th>← 速い | 遅い →</th><th>判定</th></tr>'
    )
    return (
        f'<div class="wide"><table><thead>{head}</thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def _heat(run: Run) -> str:
    modes, categories = run.summary["modes"], run.summary["categories"]
    order = sorted(modes, key=lambda m: (-modes[m]["accuracy"], modes[m]["seconds"]))
    base = run.summary["baseline"]
    head = "".join(
        f"<th>{escape(CATEGORIES.get(c, c))}<br>"
        f"{row[base]['problems'] if base in row else 0}問</th>"
        for c, row in categories.items()
    )
    body = []
    for mode in order:
        cells = []
        for row in categories.values():
            if mode not in row:
                cells.append('<td class="c">-</td>')
                continue
            share = row[mode]["accuracy"]
            step = sum(share >= s for s in STEPS)
            ink = "high" if step >= 4 else "low"
            cells.append(
                f'<td class="c {ink}" style="background:var(--h{step})" '
                f'title="1回 {row[mode]["seconds"]:.1f}秒">{share:.0%}</td>'
            )
        body.append(f"<tr><td>{escape(run.titles.get(mode, mode))}</td>{''.join(cells)}</tr>")
    return (
        '<h3>問題の種類ごとの正答率</h3><p class="note">色が目立つほど正答率が高い。'
        "問題数が少ない種類は、数問の差で大きく変わる。</p>"
        f'<div class="wide"><table class="heat"><thead><tr><th>方式</th>{head}</tr></thead>'
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )


def _details(run: Run) -> str:
    rows = []
    for mode, r in run.summary["modes"].items():
        per = r["seconds_per_correct"]
        cells = [
            f"{r['attempts']}",
            "-" if per is None else f"{per:.1f}",
            f"{r['think_tokens']:.0f}",
            f"{r['output_tokens']:.0f}",
            f"{r['tokens_per_second']:.0f}",
            f"{r['prose']:.0%}",
            language_text(r["languages"]),
            f"{r['capped']}",
        ]
        name = escape(f"{mode} {run.titles.get(mode, '')}")
        rows.append(f"<tr><td>{name}</td>{''.join(f'<td class=n>{c}</td>' for c in cells)}</tr>")
    names = ["回数", "正解1つの秒", "思考トークン", "出力トークン", "トークン/秒", "文章の割合"]
    head = "".join(f'<th class="n">{n}</th>' for n in [*names, "考えた言葉", "上限到達"])
    return (
        '<details><summary>細かい数字</summary><div class="wide"><table><thead><tr><th>方式</th>'
        f"{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div></details>"
    )


def _finding(run: Run) -> str:
    """What the ranges allow to say, in one sentence."""
    modes, base = run.summary["modes"], run.summary["baseline"]

    def names(test: str) -> list[str]:
        return [
            escape(run.titles.get(m, m))
            for m, r in modes.items()
            if m != base and test in verdict(r)
        ]

    better = names("正答率が上がった")
    faster = names("速い、正答率の差は不明")
    parts = []
    if better:
        parts.append(f"正答率が基準より上がった方式: {'、'.join(better)}。")
    if faster:
        parts.append(f"速くなり、正答率の差がはっきりしない方式: {'、'.join(faster)}。")
    if not parts:
        parts.append("基準より速い、または正確だと言い切れて、正答率も下がらない方式はなかった。")
    if modes[base]["problems"] < FEW_PROBLEMS:
        parts.append("問題が少ないので、まだ判断できない。")
    return "".join(parts)


def page(runs: list[Run], title: str = "思考方式の比較") -> str:
    sections = []
    for run in runs:
        base = run.summary["baseline"]
        if base not in run.summary["modes"]:
            sections.append(
                f"<section><h2>{escape(run.name)}</h2><p>基準の結果がまだない。</p></section>"
            )
            continue
        errors = run.summary.get("left_out_errors", 0)
        about = (
            f"モデル: {run.meta.get('model', '?')}、思考の深さ: {run.meta.get('effort', '?')}、"
            f"{run.summary['modes'][base]['problems']}問、{len(run.summary['modes'])}方式"
            + (f"、サーバーのエラーで除いた回答: {errors}回" if errors else "")
        )
        sections.append(
            f"<section><h2>{escape(run.name)}</h2><p>{_finding(run)}</p>"
            f'<p class="note">{escape(about)}</p>{_chart(run)}{_heat(run)}{_details(run)}</section>'
        )
    return (
        '<!DOCTYPE html>\n<html lang="ja"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)}</title><style>{STYLE}</style></head><body><main>"
        f"<h1>{escape(title)}</h1>"
        '<p class="note">同じ問題を、思考の書き方だけを変えて解かせた結果。点は平均、'
        "横線は95%範囲、縦線は基準。横線が縦線にかかる方式は、差があるとは言い切れない。"
        "方式を多く比べるほど、偶然よく見えるものが混ざる。</p>"
        f"{''.join(sections)}</main></body></html>\n"
    )
