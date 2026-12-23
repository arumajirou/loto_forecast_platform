from __future__ import annotations

import pytest

from loto.research_sources.discovery import DiscoveryBudget, SourceKey, discover


def key(n: int) -> SourceKey:
    return SourceKey("github", f"fixture/repo-{n}")


@pytest.mark.parametrize(
    "kind,raw,canonical",
    [
        ("doi", "https://doi.org/10.1234/ABC", "10.1234/abc"),
        ("github", "https://github.com/Owner/Repo.git", "owner/repo"),
        ("huggingface", "https://huggingface.co/Owner/Model/", "Owner/Model"),
        ("arxiv", "https://arxiv.org/abs/2501.12345v2", "2501.12345v2"),
    ],
)
def test_identity(kind, raw, canonical):
    assert SourceKey(kind, raw).identifier == canonical


@pytest.mark.parametrize(
    "kind,value",
    [
        ("github", "owner/.."),
        ("huggingface", "owner/model/extra"),
        ("doi", "not-doi"),
        ("arxiv", "latest"),
    ],
)
def test_invalid_identity(kind, value):
    with pytest.raises(ValueError):
        SourceKey(kind, value)


def test_cycles_and_duplicate_seeds():
    result = discover([key(0), key(0)], lambda node: [key(0), key(1)])
    assert result.visited == (key(0), key(1))
    assert result.stop_reason == "EXHAUSTED"


def test_depth_limit():
    expanded = []

    def expand(node):
        expanded.append(node)
        return [key(len(expanded))]

    result = discover([key(0)], expand, budget=DiscoveryBudget(max_depth=2))
    assert result.visited == (key(0), key(1), key(2))
    assert expanded == [key(0), key(1)]


def test_source_limit():
    result = discover([key(0)], lambda _: [key(1), key(2)], budget=DiscoveryBudget(max_sources=2))
    assert result.visited == (key(0), key(1))
    assert result.pending == ((key(2), 1),)
    assert result.stop_reason == "SOURCE_BUDGET"


def test_failure_counts_against_budget():
    def expand(node):
        raise TimeoutError("fixture")

    result = discover([key(0)], expand)
    assert result.visited == result.failures == (key(0),)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_depth": 4},
        {"max_sources": 61},
        {"max_experiments": 13},
        {"max_sources": True},
    ],
)
def test_budget_limits(kwargs):
    with pytest.raises(ValueError):
        DiscoveryBudget(**kwargs)
