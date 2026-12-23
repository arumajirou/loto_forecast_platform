from __future__ import annotations

import json
import pickle
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from loto.statsforecast.certify import (
    TARGET_VERSION,
    _model_result_satisfies_formal_contract,
    certify_installed_runtime,
    compare_predictions,
)
from loto.statsforecast.inventory import MODEL_NAMES


class FakeNaive:
    uses_exog = False

    def __init__(self, alias: str = "Naive") -> None:
        self.alias = alias


class FakeStatsForecast:
    def __init__(self, *, models, freq, n_jobs) -> None:
        self.models = models
        self.freq = freq
        self.n_jobs = n_jobs
        self._ids: list[str] = []
        self._last_ds: dict[str, int] = {}

    def forecast(self, *, df, h, level):
        assert level is None
        return self._prediction(df, h)

    def fit(self, *, df):
        self._ids = [str(value) for value in df["unique_id"].unique()]
        self._last_ds = {
            str(unique_id): int(group["ds"].max())
            for unique_id, group in df.groupby("unique_id", sort=False)
        }
        return self

    def predict(self, *, h):
        rows = []
        for unique_id in self._ids:
            for step in range(1, h + 1):
                rows.append(
                    {
                        "unique_id": unique_id,
                        "ds": self._last_ds[unique_id] + step,
                        "Naive": 1.0,
                    }
                )
        return pd.DataFrame(rows)

    def save(self, *, path) -> None:
        with Path(path).open("wb") as stream:
            pickle.dump(self, stream)

    @staticmethod
    def load(path):
        with Path(path).open("rb") as stream:
            return pickle.load(stream)

    @staticmethod
    def _prediction(df, h):
        rows = []
        for unique_id, group in df.groupby("unique_id", sort=False):
            last_ds = int(group["ds"].max())
            for step in range(1, h + 1):
                rows.append({"unique_id": unique_id, "ds": last_ds + step, "Naive": 1.0})
        return pd.DataFrame(rows)


def test_prediction_comparison_detects_equal_lifecycle_outputs() -> None:
    frame = pd.DataFrame({"unique_id": ["a"], "ds": [2], "Naive": [1.0]})
    result = compare_predictions(frame, frame.copy(deep=True))
    assert result["passed"] is True
    assert result["max_abs_diff"] == 0.0


def test_certifier_writes_durable_partial_bundle_for_selected_model(tmp_path) -> None:
    module = SimpleNamespace(__all__=("Naive",), Naive=FakeNaive)
    run_dir = certify_installed_runtime(
        tmp_path,
        run_id="runtime-test",
        selected_models=["Naive"],
        core_class=FakeStatsForecast,
        models_module=module,
        injected_version=TARGET_VERSION,
    )
    assert (run_dir / "CONFIG.json").is_file()
    assert (run_dir / "MODEL_RUNTIME_MATRIX.json").is_file()
    assert (run_dir / "VERIFICATION_REPORT.json").is_file()
    assert (run_dir / "ARTIFACT_MANIFEST.json").is_file()
    assert (run_dir / "SHA256SUMS").is_file()
    result = pd.read_json(run_dir / "MODEL_RUNTIME_MATRIX.json").iloc[0]
    assert result["status"] == "VERIFIED"
    assert result["lifecycle_status"] == "VERIFIED"
    assert bool(result["lifecycle_requested"]) is True
    assert result["forecast_mode"] == "point"
    assert result["requested_levels"] == []
    assert result["device"] == "cpu"
    assert bool(result["gpu_not_applicable"]) is True
    assert bool(result["cpu_fallback"]) is False
    report = pd.read_json(run_dir / "VERIFICATION_REPORT.json", typ="series")
    assert bool(report["formal_pass"]) is False
    assert report["status"] == "PARTIALLY_VERIFIED"


def test_missing_distribution_is_retained_as_partial_evidence(tmp_path) -> None:
    run_dir = certify_installed_runtime(
        tmp_path,
        run_id="missing-runtime",
        selected_models=["Naive"],
    )
    report = pd.read_json(run_dir / "VERIFICATION_REPORT.json", typ="series")
    assert report["status"] == "PARTIALLY_VERIFIED"
    package = pd.read_json(run_dir / "PACKAGE_EVIDENCE.json", typ="series")
    assert package["status"] == "DEPENDENCY_MISSING"


def test_version_mismatch_is_not_relabelled_as_missing(tmp_path) -> None:
    run_dir = certify_installed_runtime(
        tmp_path,
        run_id="version-mismatch",
        selected_models=["Naive"],
        injected_version="2.0.3",
    )
    package = pd.read_json(run_dir / "PACKAGE_EVIDENCE.json", typ="series")
    inventory = pd.read_json(run_dir / "RUNTIME_INVENTORY.json", typ="series")
    assert package["status"] == "UNSUPPORTED_BY_VERSION"
    assert inventory["status"] == "UNSUPPORTED_BY_VERSION"


def _formal_result(**overrides):
    result = {
        "status": "VERIFIED",
        "expected_status": "EXPECTED_PASS",
        "lifecycle_status": "VERIFIED",
        "device": "cpu",
        "device_type": "cpu",
        "gpu_not_applicable": True,
        "gpu_pid": None,
        "vram_mb": None,
        "cpu_fallback": False,
        "n_jobs": 1,
        "forecast_mode": "point",
        "requested_levels": [],
    }
    result.update(overrides)
    return result


def test_formal_model_contract_requires_lifecycle_and_cpu_evidence() -> None:
    assert _model_result_satisfies_formal_contract(_formal_result()) is True
    assert (
        _model_result_satisfies_formal_contract(_formal_result(lifecycle_status="NOT_REQUESTED"))
        is False
    )
    assert _model_result_satisfies_formal_contract(_formal_result(device="cuda")) is False
    assert (
        _model_result_satisfies_formal_contract(
            _formal_result(forecast_mode="interval", requested_levels=[80, 90])
        )
        is False
    )


def test_expected_negative_formal_contract_requires_lifecycle_not_applicable() -> None:
    result = _formal_result(
        status="EXPECTED_NEGATIVE_PASS",
        expected_status="EXPECTED_NEGATIVE_PASS",
        lifecycle_status="EXPECTED_NOT_APPLICABLE",
    )
    assert _model_result_satisfies_formal_contract(result) is True
    result["lifecycle_status"] = "NOT_REQUESTED"
    assert _model_result_satisfies_formal_contract(result) is False


class _AnyModelStatsForecast(FakeStatsForecast):
    """Fake runtime that gives NaNModel the non-finite output it is expected to have."""

    def __init__(self, *, models, freq, n_jobs) -> None:
        super().__init__(models=models, freq=freq, n_jobs=n_jobs)
        self._nan = type(models[0]).__name__ == "NaNModel"

    def forecast(self, *, df, h, level, X_df=None):
        prediction = super().forecast(df=df, h=h, level=level)
        if self._nan:
            prediction["Naive"] = float("nan")
        return prediction

    def predict(self, *, h, X_df=None):
        return super().predict(h=h)


def _full_module() -> SimpleNamespace:
    def init(self, **kwargs) -> None:
        self.kwargs = kwargs

    module = SimpleNamespace(__all__=MODEL_NAMES)
    for name in MODEL_NAMES:
        setattr(module, name, type(name, (), {"__init__": init, "__module__": __name__}))
    return module


@pytest.mark.parametrize(
    ("selected", "lifecycle", "formal_pass"),
    [
        (MODEL_NAMES, True, True),
        (MODEL_NAMES, False, False),
        (tuple(reversed(MODEL_NAMES)), True, False),
    ],
    ids=["complete", "lifecycle-skipped", "reordered-selection"],
)
def test_formal_pass_requires_lifecycle_and_pinned_order(
    tmp_path, monkeypatch, selected, lifecycle, formal_pass
) -> None:
    module = _full_module()
    monkeypatch.setattr(
        _AnyModelStatsForecast, "save", lambda self, *, path: Path(path).write_bytes(b"")
    )
    saved: list[_AnyModelStatsForecast] = []
    original_fit = _AnyModelStatsForecast.fit

    def fit(self, *, df):
        saved.append(self)
        return original_fit(self, df=df)

    monkeypatch.setattr(_AnyModelStatsForecast, "fit", fit)
    monkeypatch.setattr(_AnyModelStatsForecast, "load", staticmethod(lambda _path: saved[-1]))
    run_dir = certify_installed_runtime(
        tmp_path,
        run_id="formal-gate",
        selected_models=selected,
        model_parameters={"SklearnModel": {"model": "injected"}},
        lifecycle=lifecycle,
        core_class=_AnyModelStatsForecast,
        models_module=module,
        injected_version=TARGET_VERSION,
    )
    report = json.loads((run_dir / "VERIFICATION_REPORT.json").read_text(encoding="utf-8"))
    assert report["inventory_status"] == "VERIFIED"
    assert report["status_counts"] == {"EXPECTED_NEGATIVE_PASS": 1, "VERIFIED": 40}
    assert report["formal_pass"] is formal_pass
