"""Pure policy tests; never modify GitHub, Runner, or DB settings."""
from dataclasses import replace

import pytest

from scripts.delivery_guard import BRANCH, CANONICAL, Evidence, check_delivery

URL = f"https://github.com/{CANONICAL}.git"
EVIDENCE = Evidence(True, True, True, True, True)
ARGS = dict(
    fetch_urls=[URL], push_urls=[URL], branch=BRANCH,
    head="a" * 40, approved_head="a" * 40,
    base="b" * 40, approved_base="b" * 40,
    candidate_digest="c" * 64, scanned_digest="c" * 64,
    pr_number=441, is_draft=True, phase="draft", evidence=EVIDENCE,
)


def test_draft_exception() -> None:
    check_delivery(**ARGS)


@pytest.mark.parametrize("changes", [
    {"fetch_urls": ["https://github.com/example/other.git"]},
    {"push_urls": ["https://github.com/example/other.git"]},
    {"push_urls": [URL, URL]}, {"fetch_urls": []},
    {"branch": "main"}, {"branch": "other"}, {"pr_number": 440},
    {"head": "d" * 40}, {"base": "d" * 40},
    {"candidate_digest": "d" * 64}, {"scanned_digest": "c"},
    {"is_draft": False}, {"phase": "unknown"},
])
def test_bad_identity(changes) -> None:
    with pytest.raises(ValueError):
        check_delivery(**(ARGS | changes))


@pytest.mark.parametrize("field", [
    "actions_disabled", "current_runner_safe", "scanner_passed",
    "scope_approved", "targeted_tests_passed",
])
@pytest.mark.parametrize("value", [False, None])
def test_missing_evidence(field, value) -> None:
    with pytest.raises(ValueError):
        check_delivery(**(ARGS | {"evidence": replace(EVIDENCE, **{field: value})}))


FULL = replace(EVIDENCE, permanent_isolation=True, independent_judge=True,
               final_quality_passed=True, formal_acceptance_passed=True,
               merge_approved=True)


def test_complete_merge() -> None:
    check_delivery(**(ARGS | {"phase": "merge", "is_draft": False, "evidence": FULL}))


@pytest.mark.parametrize("field", [
    "permanent_isolation", "independent_judge", "final_quality_passed",
    "formal_acceptance_passed", "merge_approved",
])
def test_merge_cannot_use_draft_exception(field) -> None:
    with pytest.raises(ValueError):
        check_delivery(**(ARGS | {"phase": "merge", "is_draft": False,
                                  "evidence": replace(FULL, **{field: False})}))
