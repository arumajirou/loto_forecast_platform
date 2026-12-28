"""T-5242 (issue 504): the three runners verify weights before any loader runs."""

from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import torch

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX40 = "0123456789abcdef0123456789abcdef01234567"
TIREX_REPO = "NX-AI/TiRex-2"
GRANITE_REPO = "ibm-granite/granite-timeseries-ttm-r2"
LAG_REPO = "time-series-foundation-models/Lag-Llama"
RUNNER_SCRIPTS = [
    "run_tirex_provider.py",
    "run_granite_ttm_provider.py",
    "run_lag_llama_provider.py",
]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(model_id: str, files: dict[str, str]) -> dict[str, Any]:
    return {"model_id": model_id, "revision": HEX40, "files": files}


def _load_runner(module_name: str, script_name: str) -> types.ModuleType:
    path = REPO_ROOT / "scripts" / script_name
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _stub_dotted(monkeypatch: pytest.MonkeyPatch, name: str, **attrs: Any) -> None:
    parts = name.split(".")
    for depth in range(1, len(parts) + 1):
        dotted = ".".join(parts[:depth])
        module = types.ModuleType(dotted)
        if depth == len(parts):
            for key, value in attrs.items():
                setattr(module, key, value)
        monkeypatch.setitem(sys.modules, name=dotted, value=module)


def _forbidden_log() -> list[tuple[Any, ...]]:
    return []


def _forbidden_loader(log: list[tuple[Any, ...]]) -> Callable[..., None]:
    def loader(*args: Any, **kwargs: Any) -> None:
        log.append((args, kwargs))
        raise AssertionError("weight loader must not run after a failed check")

    return loader


def test_tirex_loader_not_called_when_check_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / "tirex"
    snapshot.mkdir()
    (snapshot / "model-config.yaml").write_text("model: acme\n", encoding="utf-8")
    (snapshot / "model.safetensors").write_bytes(b"weights")
    manifest = _manifest(
        TIREX_REPO,
        {
            "model-config.yaml": _sha256(b"model: acme\n"),
            "model.safetensors": _sha256(b"tampered"),
        },
    )
    loader_log = _forbidden_log()
    _stub_dotted(
        monkeypatch, "tirex2", TimeseriesType=object, load_model=_forbidden_loader(loader_log)
    )
    runner = _load_runner("tirex_runner_under_test", "run_tirex_provider.py")
    request = {"snapshot_path": str(snapshot), "device": "cpu", "manifest": manifest}
    with pytest.raises(ValueError, match="sha256"):
        runner.run_provider(request)
    assert loader_log == []


def test_granite_ttm_loader_not_called_when_check_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / "granite"
    snapshot.mkdir()
    (snapshot / "model.safetensors").write_bytes(b"weights")
    manifest = _manifest(GRANITE_REPO, {"model.safetensors": _sha256(b"tampered")})
    loader_log = _forbidden_log()
    mixer = types.SimpleNamespace(from_pretrained=_forbidden_loader(loader_log))
    _stub_dotted(monkeypatch, "tsfm_public", TinyTimeMixerForPrediction=mixer)
    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "snapshot_download", lambda **kw: str(snapshot))
    runner = _load_runner("granite_runner_under_test", "run_granite_ttm_provider.py")
    request = {"device": "cpu", "manifest": manifest}
    with pytest.raises(ValueError, match="sha256"):
        runner.run_provider(request)
    assert loader_log == []


def test_lag_llama_loader_not_called_when_check_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / HEX40
    snapshot.mkdir()
    (snapshot / "lag-llama.ckpt").write_bytes(b"weights")
    manifest = _manifest(LAG_REPO, {"lag-llama.ckpt": _sha256(b"tampered")})
    loader_log = _forbidden_log()
    _stub_dotted(monkeypatch, "gluonts.dataset.common", ListDataset=object)
    _stub_dotted(monkeypatch, "lag_llama.gluon.estimator", LagLlamaEstimator=object)
    monkeypatch.setattr(torch, "load", _forbidden_loader(loader_log))
    runner = _load_runner("lag_runner_under_test", "run_lag_llama_provider.py")
    request = {
        "snapshot_path": str(snapshot),
        "revision": HEX40,
        "device": "cpu",
        "manifest": manifest,
    }
    with pytest.raises(ValueError, match="sha256"):
        runner.run_provider(request)
    assert loader_log == []


def test_lag_llama_blocked_until_weights_converted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / HEX40
    snapshot.mkdir()
    (snapshot / "lag-llama.ckpt").write_bytes(b"weights")
    manifest = _manifest(LAG_REPO, {"lag-llama.ckpt": _sha256(b"weights")})
    loader_log = _forbidden_log()
    _stub_dotted(monkeypatch, "gluonts.dataset.common", ListDataset=object)
    _stub_dotted(monkeypatch, "lag_llama.gluon.estimator", LagLlamaEstimator=object)
    monkeypatch.setattr(torch, "load", _forbidden_loader(loader_log))
    runner = _load_runner("lag_runner_under_test", "run_lag_llama_provider.py")
    request = {
        "snapshot_path": str(snapshot),
        "revision": HEX40,
        "device": "cpu",
        "manifest": manifest,
    }
    response = runner.run_provider(request)
    assert response["status"] == "BLOCKED"
    assert loader_log == []


def test_no_runner_uses_weights_only_false() -> None:
    pattern = re.compile(r"weights_only[^\n=]*=\s*False")
    offenders = []
    for name in RUNNER_SCRIPTS:
        source = (REPO_ROOT / "scripts" / name).read_text(encoding="utf-8")
        if pattern.search(source):
            offenders.append(name)
    assert offenders == []
