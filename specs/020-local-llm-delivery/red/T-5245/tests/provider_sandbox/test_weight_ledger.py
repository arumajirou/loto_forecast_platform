"""T-5245 (issue 504): providers send the stored ledger entry as request["manifest"]
and stop with MODEL_WEIGHTS_UNVERIFIED before the subprocess when there is none."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from loto.models.weight_ledger import load_ledger

from loto.models.catalog import ModelSpec
from loto.models.providers.base import FoundationProviderError
from loto.models.providers.granite_ttm import GraniteTTMProvider
from loto.models.providers.tirex import TiRexProvider

GRANITE_REPO = "ibm-granite/granite-timeseries-ttm-r2"
TIREX_REPO = "NX-AI/TiRex-2"
GRANITE_REV = "a" * 40
FOREIGN_REV = "c" * 40
TIREX_REV = TiRexProvider.revision
FILE = "model.safetensors"
SHA = "b" * 64
GRANITE_ENTRY: dict[str, Any] = {
    "model_id": "granite-ttm-r2",
    "revision": GRANITE_REV,
    "files": {FILE: SHA},
}
TIREX_ENTRY: dict[str, Any] = {
    "model_id": "tirex-2",
    "revision": TIREX_REV,
    "files": {FILE: SHA},
}


def _spec(model_id: str) -> ModelSpec:
    return ModelSpec(
        model_id=model_id, family="ts", library="loto", task="forecast", class_name="Provider"
    )


def _history() -> pd.DataFrame:
    return pd.DataFrame({f"n{i}": [float(i)] for i in range(1, 8)})


def _ledger(tmp_path: Path, *, granite: bool = True, tirex: bool = True) -> Path:
    entries: dict[str, Any] = {}
    if granite:
        entries[GRANITE_REPO] = dict(GRANITE_ENTRY)
    if tirex:
        entries[TIREX_REPO] = dict(TIREX_ENTRY)
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def _granite(ledger: Path) -> GraniteTTMProvider:
    return GraniteTTMProvider(
        _spec("granite"), {}, seed=0, device="cpu", precision="float32", ledger_path=ledger
    )


def _tirex(ledger: Path) -> TiRexProvider:
    return TiRexProvider(
        _spec("tirex"), {}, seed=0, device="cpu", precision="float32", ledger_path=ledger
    )


def _fake_run(calls: list[dict[str, Any]]) -> Any:
    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        request_path = Path(argv[argv.index("--request") + 1])
        response_path = Path(argv[argv.index("--response") + 1])
        calls.append(json.loads(request_path.read_text(encoding="utf-8")))
        response_path.write_text(
            json.dumps(
                {
                    "status": "OK",
                    "schema_version": 1,
                    "provider_version": "test",
                    "predictions": [1.0] * 7,
                }
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(argv, 0, "", "")

    return run


def _stub(monkeypatch: pytest.MonkeyPatch, calls: list[dict[str, Any]]) -> None:
    monkeypatch.setattr(subprocess, "run", _fake_run(calls))
    monkeypatch.setattr(
        GraniteTTMProvider, "validate_environment", lambda self: {"stub": "granite"}
    )
    monkeypatch.setattr(TiRexProvider, "validate_environment", lambda self: {"stub": "tirex"})


def test_load_ledger_returns_entry_and_rejects_unknown_repo(tmp_path: Path) -> None:
    path = _ledger(tmp_path)
    assert load_ledger(path, GRANITE_REPO) == GRANITE_ENTRY
    assert load_ledger(path, TIREX_REPO) == TIREX_ENTRY
    with pytest.raises(KeyError):
        load_ledger(path, "no/such-repo")
    with pytest.raises(KeyError):
        load_ledger(tmp_path / "absent.json", GRANITE_REPO)


def test_request_manifest_equals_ledger_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    _stub(monkeypatch, calls)
    _granite(_ledger(tmp_path)).predict(_history())
    _tirex(_ledger(tmp_path)).predict(_history())
    assert calls[0]["manifest"] == GRANITE_ENTRY
    assert calls[1]["manifest"] == TIREX_ENTRY


def test_granite_request_revision_comes_from_ledger_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    _stub(monkeypatch, calls)
    entry = dict(GRANITE_ENTRY, revision=FOREIGN_REV)
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({GRANITE_REPO: entry}), encoding="utf-8")
    _granite(path).predict(_history())
    assert calls[0]["revision"] == FOREIGN_REV
    assert calls[0]["manifest"] == entry


def test_tirex_entry_with_foreign_revision_counts_as_no_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    _stub(monkeypatch, calls)
    entry = dict(TIREX_ENTRY, revision=FOREIGN_REV)
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({TIREX_REPO: entry}), encoding="utf-8")
    with pytest.raises(FoundationProviderError) as info:
        _tirex(path).predict(_history())
    assert info.value.status == "MODEL_WEIGHTS_UNVERIFIED"
    assert calls == []


def test_provider_without_entry_stops_before_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    _stub(monkeypatch, calls)
    partial = _ledger(tmp_path, tirex=False)
    with pytest.raises(FoundationProviderError) as info:
        _tirex(partial).predict(_history())
    assert info.value.status == "MODEL_WEIGHTS_UNVERIFIED"
    with pytest.raises(FoundationProviderError) as info:
        _granite(tmp_path / "absent.json").predict(_history())
    assert info.value.status == "MODEL_WEIGHTS_UNVERIFIED"
    assert calls == []
