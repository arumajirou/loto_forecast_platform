"""T-5245 (issue 504): providers put the stored ledger entry into the request manifest."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from loto.models.weight_ledger import load_ledger

from loto.models.catalog import ModelSpec
from loto.models.providers.base import FoundationProviderError
from loto.models.providers.granite_ttm import GraniteTTMProvider
from loto.models.providers.tirex import TiRexProvider

GRANITE_REPO = GraniteTTMProvider.repo_id
TIREX_REPO = TiRexProvider.repo_id
TIREX_REV = TiRexProvider.revision
REV_A = "a" * 40
REV_B = "b" * 40


def _entry(repo: str, revision: str) -> dict[str, Any]:
    return {"model_id": repo, "revision": revision, "files": {"model.safetensors": "0" * 64}}


def _ledger_file(tmp_path: Path, entries: dict[str, Any]) -> Path:
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def _history() -> pd.DataFrame:
    return pd.DataFrame([[1.0] * 7], columns=[f"n{i}" for i in range(1, 8)])


def _response() -> dict[str, Any]:
    return {
        "status": "OK",
        "schema_version": 1,
        "provider_version": "test-1",
        "predictions": [1.0] * 7,
        "finite": True,
        "artifact_reference": {},
        "properties": {
            "license": "test",
            "weight_sha256": "0" * 64,
            "config_sha256": "1" * 64,
        },
        "gpu_evidence": {"device": "cpu"},
    }


def _fake_run(captured: list[dict[str, Any]]) -> Callable[..., subprocess.CompletedProcess[str]]:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        request_path = Path(command[command.index("--request") + 1])
        response_path = Path(command[command.index("--response") + 1])
        captured.append(json.loads(request_path.read_text(encoding="utf-8")))
        response_path.write_text(json.dumps(_response()), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")

    return run


def _make(
    monkeypatch: pytest.MonkeyPatch,
    cls: Any,
    repo: str,
    ledger: Path,
    captured: list[dict[str, Any]],
) -> Any:
    spec = ModelSpec(repo, "foundation", "subprocess", "forecast", cls.__name__)
    provider = cls(
        spec,
        {"ledger_path": str(ledger), "provider_timeout": 5},
        seed=0,
        device="cpu",
        precision="float32",
    )
    monkeypatch.setattr(provider, "validate_environment", lambda: {})
    monkeypatch.setattr(subprocess, "run", _fake_run(captured))
    return provider


def test_load_ledger_returns_entry_and_rejects_unknown_repo(tmp_path: Path) -> None:
    ledger = _ledger_file(tmp_path, {GRANITE_REPO: _entry(GRANITE_REPO, REV_A)})
    entry = load_ledger(ledger, GRANITE_REPO)
    assert entry["model_id"] == GRANITE_REPO
    assert entry["revision"] == REV_A
    assert entry["files"] == {"model.safetensors": "0" * 64}
    with pytest.raises(KeyError):
        load_ledger(ledger, "unknown/repo")


def test_granite_request_manifest_equals_ledger_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _entry(GRANITE_REPO, REV_A)
    ledger = _ledger_file(tmp_path, {GRANITE_REPO: entry})
    captured: list[dict[str, Any]] = []
    provider = _make(monkeypatch, GraniteTTMProvider, GRANITE_REPO, ledger, captured)
    provider.predict(_history())
    assert len(captured) == 1
    assert captured[0]["manifest"] == entry
    assert captured[0]["model_id"] == GRANITE_REPO


def test_tirex_request_manifest_equals_ledger_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _entry(TIREX_REPO, TIREX_REV)
    ledger = _ledger_file(tmp_path, {TIREX_REPO: entry})
    captured: list[dict[str, Any]] = []
    provider = _make(monkeypatch, TiRexProvider, TIREX_REPO, ledger, captured)
    provider.predict(_history())
    assert len(captured) == 1
    assert captured[0]["manifest"] == entry


def test_granite_request_revision_comes_from_ledger_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _ledger_file(tmp_path, {GRANITE_REPO: _entry(GRANITE_REPO, REV_B)})
    captured: list[dict[str, Any]] = []
    provider = _make(monkeypatch, GraniteTTMProvider, GRANITE_REPO, ledger, captured)
    provider.predict(_history())
    assert len(captured) == 1
    assert captured[0]["revision"] == REV_B


def test_tirex_entry_with_other_revision_counts_as_no_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _ledger_file(tmp_path, {TIREX_REPO: _entry(TIREX_REPO, REV_B)})
    captured: list[dict[str, Any]] = []
    provider = _make(monkeypatch, TiRexProvider, TIREX_REPO, ledger, captured)
    with pytest.raises(FoundationProviderError) as excinfo:
        provider.predict(_history())
    assert excinfo.value.status == "MODEL_WEIGHTS_UNVERIFIED"
    assert captured == []


def test_granite_without_entry_raises_before_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = tmp_path / "missing.json"  # a missing ledger file means no entries
    captured: list[dict[str, Any]] = []
    provider = _make(monkeypatch, GraniteTTMProvider, GRANITE_REPO, ledger, captured)
    with pytest.raises(FoundationProviderError) as excinfo:
        provider.predict(_history())
    assert excinfo.value.status == "MODEL_WEIGHTS_UNVERIFIED"
    assert captured == []


def test_tirex_without_entry_raises_before_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger = _ledger_file(tmp_path, {GRANITE_REPO: _entry(GRANITE_REPO, REV_A)})
    captured: list[dict[str, Any]] = []
    provider = _make(monkeypatch, TiRexProvider, TIREX_REPO, ledger, captured)
    with pytest.raises(FoundationProviderError) as excinfo:
        provider.predict(_history())
    assert excinfo.value.status == "MODEL_WEIGHTS_UNVERIFIED"
    assert captured == []
