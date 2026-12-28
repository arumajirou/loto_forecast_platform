"""Spec 020: the GitHub view of the backlog, tested without network access."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scripts.sdd.backlog import Backlog
from scripts.sdd.github_sync import MARKER, Sync, comment_body, next_card, stage

ROOT = Path(__file__).resolve().parents[2]


class FakeGitHub:
    """Answers the read calls and stores comments."""

    def __init__(self) -> None:
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        path = next(arg for arg in args if arg.startswith("repos/")).split("?")[0]
        body = next((arg[5:] for arg in args if arg.startswith("body=")), None)
        if body is None:
            return json.dumps(self.comments.get(path, []))
        row = {"id": 1, "user": {"login": "arumajirou"}, "body": body}
        self.comments.setdefault(path, []).append(row)
        return "{}"


def test_comment_lists_every_card_of_the_issue() -> None:
    backlog = Backlog(ROOT)
    issue = next(i for i in backlog.issues if i["number"] == 480)
    body = comment_body(backlog, issue, "https://example.com/spec")
    assert body.startswith(MARKER)
    for task_id in ("T-5001", "T-5002", "T-5003", "T-5004", "T-5005"):
        assert f"https://example.com/spec/cards/{task_id}.md" in body


def test_dry_run_writes_nothing() -> None:
    github = FakeGitHub()
    sync = Sync(Backlog(ROOT), "main", apply=False, gh=github)
    sync.comments()
    assert len(sync.writes) == 25
    assert github.comments == {}


def test_second_run_changes_nothing() -> None:
    github = FakeGitHub()
    Sync(Backlog(ROOT), "main", apply=True, gh=github).comments()
    again = Sync(Backlog(ROOT), "main", apply=True, gh=github)
    again.comments()
    assert again.writes == []


def test_stage_and_next_card_follow_the_task_states() -> None:
    backlog = Backlog(ROOT)
    for task in backlog.tasks:
        task["state"] = "done"
    assert stage(backlog, 480) == "Done"
    assert next_card(backlog, 480) == ""
    backlog.by_id["T-5004"]["state"] = "needs_red"
    assert (stage(backlog, 480), next_card(backlog, 480)) == ("Needs test", "T-5004")
    backlog.by_id["T-5005"]["state"] = "ready"
    assert stage(backlog, 480) == "Ready"
    backlog.by_id["T-5051"]["state"] = "needs_owner"
    assert stage(backlog, 485) == "Needs decision"
