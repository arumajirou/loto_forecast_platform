from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime

import pytest

from loto.research_sources.hf_discovery import candidates_from_audit
from loto.research_sources.registry import load_registry
from loto.research_sources.registry_model import ResearchSourceRegistry


def report(repo: str = "fixture/model", revision: str = "a" * 40) -> dict:
    return {
        "schema_version": 1,
        "status": "PASS",
        "expected_models": 1,
        "audited_models": 1,
        "failed_models": 0,
        "errors": [],
        "results": [
            {
                "repo_id": repo,
                "revision": revision,
                "source": f"https://huggingface.co/{repo}/tree/{revision}",
                "private": False,
                "gated_required": False,
                "disabled": False,
                "trust_remote_code_candidate": False,
            }
        ],
    }


def empty_registry() -> ResearchSourceRegistry:
    return ResearchSourceRegistry(
        schema_version="1.0.0",
        generated_at=datetime.now(UTC),
        records=(),
    )


def test_new_candidate_is_not_certified() -> None:
    (candidate,) = candidates_from_audit(report(), empty_registry())
    assert candidate.relation == "NEW_REPOSITORY"
    assert not candidate.runtime_certified
    assert "LICENSE_REVIEW_REQUIRED" in candidate.blockers


def test_existing_registry_revision_relations() -> None:
    registry = load_registry("configs/research_sources/registry.v1.json")
    record = next(
        r
        for r in registry.records
        if not isinstance(r.official_model_repository, str)
        and r.official_model_repository.url.startswith("https://huggingface.co/")
    )
    repo = record.official_model_repository.url.removeprefix("https://huggingface.co/")
    revision = "a" * 40
    # Use a synthetic, in-memory revision only; never pin or certify a real model.
    payload = registry.model_dump(mode="json")
    payload["records"] = [record.model_dump(mode="json")]
    payload["records"][0]["model_revision"] = revision
    payload["records"][0]["superseded_by_source_id"] = None
    pinned_fixture = ResearchSourceRegistry.model_validate_json(json.dumps(payload))
    (candidate,) = candidates_from_audit(report(repo, revision), pinned_fixture)
    assert candidate.relation == "EXISTING_REVISION"
    assert not candidate.runtime_certified
    (candidate,) = candidates_from_audit(report(repo, "f" * 40), pinned_fixture)
    assert candidate.relation == "NEW_REVISION"
    assert not candidate.runtime_certified

    # The real registry may contain unpinned or newly pinned records.
    revisions = {
        r.model_revision
        for r in registry.records
        if not isinstance(r.official_model_repository, str)
        and r.official_model_repository.url.rstrip("/")
        == record.official_model_repository.url.rstrip("/")
    }
    (candidate,) = candidates_from_audit(report(repo, revision), registry)
    assert candidate.relation == ("EXISTING_REVISION" if revision in revisions else "NEW_REVISION")
    assert not candidate.runtime_certified


@pytest.mark.parametrize("case", ["status", "count", "revision", "source", "duplicate"])
def test_bad_audit_rejected(case: str) -> None:
    value = report()
    if case == "status":
        value["status"] = "BLOCKED"
    elif case == "count":
        value["expected_models"] = 2
    elif case == "revision":
        value["results"][0]["revision"] = "main"
    elif case == "source":
        value["results"][0]["source"] = "https://example.org/model"
    else:
        value["results"].append(deepcopy(value["results"][0]))
        value["expected_models"] = value["audited_models"] = 2
    with pytest.raises(ValueError):
        candidates_from_audit(value, empty_registry())


def test_missing_and_true_flags_require_review() -> None:
    value = report()
    del value["results"][0]["private"]
    value["results"][0]["trust_remote_code_candidate"] = True
    (candidate,) = candidates_from_audit(value, empty_registry())
    assert "PRIVATE_REVIEW_REQUIRED" in candidate.blockers
    assert "TRUST_REMOTE_CODE_CANDIDATE_REVIEW_REQUIRED" in candidate.blockers
