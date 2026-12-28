#!/usr/bin/env python3
"""Show the spec 020 backlog on GitHub: issue comments, sub-issues and one Projects board.

Dry run by default; --apply writes. It never edits issue bodies, labels or assignees, because those
events start workflows in this repository. A second run without model changes writes nothing.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.sdd.backlog import SPEC, Backlog, as_list  # noqa: E402

MARKER = "<!-- spec-020-backlog -->"
BOARD_TITLE = "Loto 修正の進行表（Qwen4）"
STAGES = ("Ready", "Needs test", "Needs decision", "Done")
PRIORITIES = ("P0", "P1", "P2")
STATE_LABEL = {
    "ready": "Qwen4 に渡せます",
    "needs_red": "テスト作成待ち",
    "needs_owner": "所有者の判断待ち",
    "needs_runtime": "実機での確認待ち",
    "done": "完了",
}
Runner = Callable[[list[str]], str]


def run_gh(args: list[str]) -> str:
    result = subprocess.run(["gh", *args], check=False, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"gh {' '.join(args[:3])} failed: {result.stderr.strip()}")
    return result.stdout


def issue_tasks(backlog: Backlog, number: int) -> list[dict[str, Any]]:
    return [task for task in backlog.tasks if task["issue"] == number]


def stage(backlog: Backlog, number: int) -> str:
    states = {task["state"] for task in issue_tasks(backlog, number)}
    if states and states <= {"done"}:
        return "Done"
    if "ready" in states:
        return "Ready"
    return "Needs test" if "needs_red" in states else "Needs decision"


def next_card(backlog: Backlog, number: int) -> str:
    return next((str(t["id"]) for t in issue_tasks(backlog, number) if t["state"] != "done"), "")


def comment_body(backlog: Backlog, issue: dict[str, Any], base: str) -> str:
    deps = "、".join(f"#{n}" for n in issue["depends_on"]) or "なし"
    lines = [
        MARKER,
        "## 修正カードの一覧",
        "",
        f"優先度は {issue['priority']}、進める順番は {issue['wave']} 番目のグループです。"
        f"先に必要な issue: {deps}",
        "",
    ]
    for task in issue_tasks(backlog, issue["number"]):
        mark = "x" if task["state"] == "done" else " "
        needs = as_list(task, "depends_on")
        after = f"（{'、'.join(needs)} の後）" if needs else ""
        lines.append(
            f"- [{mark}] [{task['id']}]({base}/cards/{task['id']}.md) {task['title']}{after}: "
            f"{STATE_LABEL[task['state']]}"
        )
    lines += [
        "",
        f"手順は[実行手順]({base}/qwen4-runbook.md)、全体は[進行表]({base}/board.md)にあります。",
        "この一覧は `scripts/sdd/github_sync.py` が更新します。直接編集しないでください。",
    ]
    return "\n".join(lines)


class Sync:
    def __init__(self, backlog: Backlog, ref: str, apply: bool, gh: Runner = run_gh) -> None:
        self.backlog = backlog
        self.apply = apply
        self.gh = gh
        self.repo = str(backlog.model["repository"])
        self.owner = self.repo.split("/")[0]
        self.base = f"https://github.com/{self.repo}/blob/{ref}/{SPEC.as_posix()}"
        self.writes: list[str] = []

    def read(self, *args: str) -> Any:
        return json.loads(self.gh(list(args)) or "null")

    def write(self, label: str, *args: str) -> str:
        self.writes.append(label)
        return self.gh(list(args)) if self.apply else ""

    def comments(self) -> None:
        for issue in self.backlog.issues:
            number = issue["number"]
            body = comment_body(self.backlog, issue, self.base)
            path = f"repos/{self.repo}/issues/{number}/comments"
            rows = self.read("api", f"{path}?per_page=100")
            mine = [
                row
                for row in rows
                if row["user"]["login"] == self.owner and row["body"].startswith(MARKER)
            ]
            if not mine:
                self.write(f"comment #{number}", "api", path, "-f", f"body={body}")
            elif mine[0]["body"].replace("\r\n", "\n") != body:
                target = f"repos/{self.repo}/issues/comments/{mine[0]['id']}"
                self.write(
                    f"update comment #{number}", "api", "-X", "PATCH", target, "-f", f"body={body}"
                )

    def sub_issues(self) -> None:
        parent = self.backlog.model["parent_issue"]
        path = f"repos/{self.repo}/issues/{parent}/sub_issues"
        linked = {row["number"] for row in self.read("api", f"{path}?per_page=100")}
        for number in self.numbers():
            if number not in linked:
                issue_id = self.read("api", f"repos/{self.repo}/issues/{number}")["id"]
                self.write(f"sub-issue #{number}", "api", path, "-F", f"sub_issue_id={issue_id}")

    def numbers(self) -> list[int]:
        listed = [issue["number"] for issue in self.backlog.issues]
        return sorted([*listed, *self.backlog.model["excluded_issues"]])

    def board(self) -> str:
        found = self.find_board()
        if found is None:
            self.write(
                "create board", "project", "create", "--owner", self.owner, "--title", BOARD_TITLE
            )
            found = self.find_board() if self.apply else None
        if found is None:
            self.writes.append("fill board")
            return ""
        number = str(found["number"])
        self.fields(number)
        self.items(number, str(found["id"]))
        return str(found["url"])

    def find_board(self) -> dict[str, Any] | None:
        listing = self.read(
            "project", "list", "--owner", self.owner, "--limit", "100", "--format", "json"
        )
        return next((p for p in listing["projects"] if p["title"] == BOARD_TITLE), None)

    def field_list(self, number: str) -> dict[str, dict[str, Any]]:
        listing = self.read(
            "project",
            "field-list",
            number,
            "--owner",
            self.owner,
            "--limit",
            "50",
            "--format",
            "json",
        )
        return {field["name"]: field for field in listing["fields"]}

    def fields(self, number: str) -> None:
        present = self.field_list(number)
        wanted: dict[str, tuple[str, tuple[str, ...]]] = {
            "Stage": ("SINGLE_SELECT", STAGES),
            "Priority": ("SINGLE_SELECT", PRIORITIES),
            "Wave": ("NUMBER", ()),
            "Depends on": ("TEXT", ()),
            "Next card": ("TEXT", ()),
        }
        for name, (kind, options) in wanted.items():
            if name in present:
                continue
            command = ["project", "field-create", number, "--owner", self.owner]
            command += ["--name", name, "--data-type", kind]
            if options:
                command += ["--single-select-options", ",".join(options)]
            self.write(f"field {name}", *command)

    def values(self, number: int) -> dict[str, Any]:
        issue = next((i for i in self.backlog.issues if i["number"] == number), None)
        if issue is None:
            return {"Stage": "Needs decision", "Priority": "P2"}
        return {
            "Stage": stage(self.backlog, number),
            "Priority": issue["priority"],
            "Wave": issue["wave"],
            "Depends on": ", ".join(f"#{n}" for n in issue["depends_on"]),
            "Next card": next_card(self.backlog, number),
        }

    def item_list(self, number: str) -> dict[int, dict[str, Any]]:
        listing = self.read(
            "project",
            "item-list",
            number,
            "--owner",
            self.owner,
            "--limit",
            "200",
            "--format",
            "json",
        )
        return {
            item["content"]["number"]: item
            for item in listing["items"]
            if item["content"].get("repository") == self.repo
        }

    def items(self, number: str, project_id: str) -> None:
        present = self.item_list(number)
        for issue in self.numbers():
            if issue not in present:
                url = f"https://github.com/{self.repo}/issues/{issue}"
                command = ["project", "item-add", number, "--owner", self.owner, "--url", url]
                added = self.write(f"item #{issue}", *command, "--format", "json")
                present[issue] = {"id": json.loads(added)["id"]} if added else {}
        fields = self.field_list(number)
        for issue in self.numbers():
            item = present.get(issue, {})
            for name, value in self.values(issue).items():
                if value == "" and not item.get(name.lower()) or item.get(name.lower()) == value:
                    continue
                self.edit(f"#{issue} {name}={value}", item, fields.get(name, {}), project_id, value)

    def edit(
        self, label: str, item: dict[str, Any], field: dict[str, Any], project_id: str, value: Any
    ) -> None:
        command = ["project", "item-edit", "--id", str(item.get("id"))]
        command += ["--project-id", project_id, "--field-id", str(field.get("id"))]
        if value == "":
            command += ["--clear"]
        elif "options" in field:
            option = next(o["id"] for o in field["options"] if o["name"] == value)
            command += ["--single-select-option-id", option]
        elif isinstance(value, int):
            command += ["--number", str(value)]
        else:
            command += ["--text", str(value)]
        self.write(label, *command)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--ref", default="main", help="branch or commit used in the links")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--only", choices=["comments", "sub-issues", "board"], action="append", default=None
    )
    args = parser.parse_args(argv)
    backlog = Backlog(args.repo_root.resolve())
    problems = backlog.problems()
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    sync = Sync(backlog, args.ref, args.apply)
    parts = args.only or ["comments", "sub-issues", "board"]
    if "comments" in parts:
        sync.comments()
    if "sub-issues" in parts:
        sync.sub_issues()
    if "board" in parts:
        print("board:", sync.board() or "not created yet")
    print("\n".join(sync.writes))
    print(f"{'applied' if args.apply else 'planned'}={len(sync.writes)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
