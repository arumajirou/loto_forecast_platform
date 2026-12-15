from pathlib import Path

import pytest

from loto.research_sources.discovery import DiscoveryBudget, SourceKey
from loto.research_sources.discovery_checkpoint import (
    TransientDiscoveryError,
    advance_discovery,
)

SEED = SourceKey("github", "fixture/seed")


def test_resume_and_deduplication(tmp_path: Path) -> None:
    path = tmp_path / "cursor.json"
    child = SourceKey("github", "fixture/child")
    state, digest = advance_discovery(path, (SEED,), lambda _: [child, child, SEED])
    assert len(state["pending"]) == 1
    state, _ = advance_discovery(
        path,
        (SEED,),
        lambda _: [SEED],
        expected_digest=digest,
    )
    assert len(state["visited"]) == 2
    assert state["status"] == "EXHAUSTED"


def test_retry_budget_survives_resume(tmp_path: Path) -> None:
    path = tmp_path / "cursor.json"
    calls = []

    def expand(key):
        calls.append(key)
        raise TransientDiscoveryError(10)

    state, digest = advance_discovery(path, (SEED,), expand, now=lambda: 100.0)
    assert state["status"] == "RETRY_WAIT"
    state, digest = advance_discovery(
        path,
        (SEED,),
        expand,
        expected_digest=digest,
        now=lambda: 105.0,
    )
    assert len(calls) == 1
    for moment in (110.0, 120.0):
        state, digest = advance_discovery(
            path,
            (SEED,),
            expand,
            expected_digest=digest,
            now=lambda moment=moment: moment,
        )
    assert len(calls) == state["requests"] == 3
    assert state["status"] == "EXHAUSTED"
    assert len(state["failures"]) == 1


@pytest.mark.parametrize("case", ["tamper", "budget", "seed", "no_digest"])
def test_resume_rejects_changed_checkpoint(tmp_path: Path, case: str) -> None:
    path = tmp_path / "cursor.json"
    _, digest = advance_discovery(path, (SEED,), lambda _: [])
    seeds = (SEED,)
    budget = DiscoveryBudget()
    if case == "tamper":
        path.write_bytes(path.read_bytes() + b" ")
    elif case == "budget":
        budget = DiscoveryBudget(max_sources=2)
    elif case == "seed":
        seeds = (SourceKey("github", "fixture/other"),)
    else:
        digest = None
    with pytest.raises(ValueError):
        advance_discovery(path, seeds, lambda _: [], budget=budget, expected_digest=digest)


def test_source_budget_survives_resume(tmp_path: Path) -> None:
    path = tmp_path / "cursor.json"
    budget = DiscoveryBudget(max_sources=1)
    state, digest = advance_discovery(
        path,
        (SEED,),
        lambda _: [SourceKey("github", "fixture/child")],
        budget=budget,
    )
    assert state["status"] == "SOURCE_BUDGET"
    state, _ = advance_discovery(
        path,
        (SEED,),
        lambda _: pytest.fail("budget exceeded"),
        budget=budget,
        expected_digest=digest,
    )
    assert state["requests"] == 1
