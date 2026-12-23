from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from loto.tirex2_campaign.lock_review import LockReviewError

RUNNER = Path(__file__).resolve().parents[2] / "scripts" / "run_tirex2_provider.py"


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    pytest.importorskip("torch")
    spec = importlib.util.spec_from_file_location("run_tirex2_provider_under_test", RUNNER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    package = ModuleType("tirex2")

    def load_model(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the model must not be loaded without a reviewed lock")

    package.load_model = load_model  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "tirex2", package)
    return module


def test_provider_stops_before_model_load_without_a_reviewed_lock(
    provider: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(provider, "REPOSITORY_ROOT", tmp_path)

    with pytest.raises(LockReviewError, match="reviewed lock artifacts are missing"):
        provider.run_provider(None)


def test_provider_validates_the_supported_runtime_lane(
    provider: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}

    def record(**kwargs: object) -> None:
        seen.update(kwargs)
        raise LockReviewError("stop here")

    monkeypatch.setattr(provider, "validate_installed_review", record)
    with pytest.raises(LockReviewError, match="stop here"):
        provider.run_provider(None)

    assert seen["runtime_lane"] == "tirex2-supported-py312"
    assert Path(str(seen["environment_path"])).name == "tirex2-supported-py312"
