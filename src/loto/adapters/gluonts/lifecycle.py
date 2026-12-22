from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .protocol import (
    GluonTSProviderRequest,
    ProviderOperation,
    ProviderStatus,
)
from .runner import ProviderInvocation, atomic_write_json, invoke_provider, sha256_file
from .serialization import (
    LifecycleOutcome,
    PredictorFitSerializeResult,
    PredictorLifecycleResult,
    PredictorReloadResult,
    fit_result_sha256,
    lifecycle_result_sha256,
    reload_result_sha256,
)


@dataclass(frozen=True)
class LifecycleInvocation:
    result: PredictorLifecycleResult
    fit_invocation: ProviderInvocation
    load_invocation: ProviderInvocation | None
    result_path: Path
    result_sha256: str
    manifest_path: Path
    manifest_sha256: str


def _provider_fit_result(invocation: ProviderInvocation) -> PredictorFitSerializeResult:
    raw = invocation.response.metadata.get("predictor_fit_serialize")
    declared_sha = invocation.response.metadata.get("predictor_fit_serialize_sha256")
    result = PredictorFitSerializeResult.model_validate(raw)
    calculated_sha = fit_result_sha256(result)
    if declared_sha != calculated_sha:
        raise ValueError("provider fit/serialize result SHA-256 mismatch")
    return result


def _provider_reload_result(invocation: ProviderInvocation) -> PredictorReloadResult:
    raw = invocation.response.metadata.get("predictor_reload")
    declared_sha = invocation.response.metadata.get("predictor_reload_sha256")
    result = PredictorReloadResult.model_validate(raw)
    calculated_sha = reload_result_sha256(result)
    if declared_sha != calculated_sha:
        raise ValueError("provider reload result SHA-256 mismatch")
    return result


def _aggregate_outcome(
    fit: PredictorFitSerializeResult,
    reload: PredictorReloadResult | None,
) -> LifecycleOutcome:
    if fit.outcome is not LifecycleOutcome.VERIFIED:
        return fit.outcome
    if reload is None:
        return LifecycleOutcome.FAILED
    return reload.outcome


def _validate_lifecycle_request(request: GluonTSProviderRequest) -> None:
    if request.operation is not ProviderOperation.FIT_PREDICT:
        raise ValueError("P5 lifecycle requires a fit_predict request")
    if not request.dataset:
        raise ValueError("P5 lifecycle requires a non-empty dataset")


def _make_fit_request(
    request: GluonTSProviderRequest,
    predictor_artifact_dir: Path,
) -> GluonTSProviderRequest:
    return request.model_copy(update={"artifact_dir": str(predictor_artifact_dir.resolve())})


def _make_reload_request(fit_request: GluonTSProviderRequest) -> GluonTSProviderRequest:
    return fit_request.model_copy(
        update={
            "request_id": f"{fit_request.request_id}-reload",
            "operation": ProviderOperation.LOAD_PREDICT,
            "dataset": [],
            "arguments": {
                **fit_request.arguments,
                "p5_reload_certification": True,
            },
        }
    )


def _run_reload_if_verified(
    fit: PredictorFitSerializeResult,
    fit_request: GluonTSProviderRequest,
    command: Sequence[str],
    artifact_root: Path,
    timeout_seconds: float,
    invoke: Callable[..., ProviderInvocation],
) -> tuple[ProviderInvocation | None, PredictorReloadResult | None]:
    if fit.outcome is not LifecycleOutcome.VERIFIED:
        return None, None
    load_request = _make_reload_request(fit_request)
    load_invocation = invoke(
        load_request,
        command,
        artifact_root,
        timeout_seconds=timeout_seconds,
    )
    return load_invocation, _provider_reload_result(load_invocation)


def _collect_lifecycle_errors(
    fit: PredictorFitSerializeResult,
    reload: PredictorReloadResult | None,
    outcome: LifecycleOutcome,
) -> list[str]:
    errors = list(fit.errors)
    if reload is not None:
        errors.extend(reload.errors)
    if outcome is LifecycleOutcome.FAILED and not errors:
        errors.append("P5 lifecycle failed without provider error detail")
    if outcome is LifecycleOutcome.BLOCKED and not errors:
        errors.append("P5 lifecycle is blocked")
    return errors


def _build_lifecycle_result(
    request: GluonTSProviderRequest,
    fit_request: GluonTSProviderRequest,
    fit: PredictorFitSerializeResult,
    reload: PredictorReloadResult | None,
    load_invocation: ProviderInvocation | None,
    outcome: LifecycleOutcome,
    errors: list[str],
) -> PredictorLifecycleResult:
    return PredictorLifecycleResult(
        lane=request.lane.value,
        outcome=outcome,
        fit_request_id=fit_request.request_id,
        load_request_id=(
            f"{fit_request.request_id}-reload" if load_invocation is not None else "not-run"
        ),
        fit=fit,
        reload=reload,
        artifact_manifest_sha256=fit.artifact_manifest_sha256,
        errors=[] if outcome is LifecycleOutcome.VERIFIED else errors,
    )


def _write_lifecycle_result(
    artifact_root: Path,
    request: GluonTSProviderRequest,
    result: PredictorLifecycleResult,
) -> tuple[Path, str]:
    lifecycle_dir = artifact_root / request.run_id / "p5-lifecycle"
    result_path = lifecycle_dir / "predictor_lifecycle.json"
    result_sha = atomic_write_json(result_path, result.model_dump(mode="json"))
    if result_sha != lifecycle_result_sha256(result):
        raise ValueError("persisted P5 lifecycle SHA-256 mismatch")
    return result_path, result_sha


def _build_lifecycle_manifest(
    request: GluonTSProviderRequest,
    fit_request: GluonTSProviderRequest,
    fit: PredictorFitSerializeResult,
    fit_invocation: ProviderInvocation,
    load_invocation: ProviderInvocation | None,
    result_sha: str,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "lane": request.lane.value,
        "fit_request_id": fit_request.request_id,
        "load_request_id": (
            load_invocation.response.request_id if load_invocation is not None else None
        ),
        "fit_response_sha256": fit_invocation.response_sha256,
        "load_response_sha256": (
            load_invocation.response_sha256 if load_invocation is not None else None
        ),
        "predictor_artifact_manifest_sha256": fit.artifact_manifest_sha256,
        "predictor_lifecycle_sha256": result_sha,
        "fit_return_code": fit_invocation.return_code,
        "load_return_code": (load_invocation.return_code if load_invocation is not None else None),
    }


def _write_lifecycle_manifest(
    artifact_root: Path,
    request: GluonTSProviderRequest,
    manifest: dict[str, object],
) -> tuple[Path, str]:
    lifecycle_dir = artifact_root / request.run_id / "p5-lifecycle"
    manifest_path = lifecycle_dir / "lifecycle_manifest.json"
    manifest_sha = atomic_write_json(manifest_path, manifest)
    if manifest_sha != sha256_file(manifest_path):
        raise ValueError("persisted lifecycle manifest SHA-256 mismatch")
    return manifest_path, manifest_sha


def _verify_verified_lifecycle(
    outcome: LifecycleOutcome,
    fit_invocation: ProviderInvocation,
    load_invocation: ProviderInvocation | None,
) -> None:
    if outcome is not LifecycleOutcome.VERIFIED:
        return
    if fit_invocation.response.status is ProviderStatus.FAILED:
        raise ValueError("VERIFIED lifecycle cannot have failed fit response")
    if load_invocation is None:
        raise ValueError("VERIFIED lifecycle requires load invocation")
    if load_invocation.response.status is ProviderStatus.FAILED:
        raise ValueError("VERIFIED lifecycle cannot have failed load response")


def certify_predictor_lifecycle(
    request: GluonTSProviderRequest,
    command: Sequence[str],
    artifact_root: Path,
    predictor_artifact_dir: Path,
    *,
    timeout_seconds: float = 600.0,
    invoke: Callable[..., ProviderInvocation] = invoke_provider,
) -> LifecycleInvocation:
    """Run fit/serialize and reload/predict in two distinct provider processes."""

    _validate_lifecycle_request(request)
    fit_request = _make_fit_request(request, predictor_artifact_dir)
    fit_invocation = invoke(
        fit_request,
        command,
        artifact_root,
        timeout_seconds=timeout_seconds,
    )
    fit = _provider_fit_result(fit_invocation)
    load_invocation, reload = _run_reload_if_verified(
        fit,
        fit_request,
        command,
        artifact_root,
        timeout_seconds,
        invoke,
    )
    outcome = _aggregate_outcome(fit, reload)
    errors = _collect_lifecycle_errors(fit, reload, outcome)
    result = _build_lifecycle_result(
        request,
        fit_request,
        fit,
        reload,
        load_invocation,
        outcome,
        errors,
    )
    result_path, result_sha = _write_lifecycle_result(artifact_root, request, result)
    manifest = _build_lifecycle_manifest(
        request,
        fit_request,
        fit,
        fit_invocation,
        load_invocation,
        result_sha,
    )
    manifest_path, manifest_sha = _write_lifecycle_manifest(artifact_root, request, manifest)
    _verify_verified_lifecycle(outcome, fit_invocation, load_invocation)

    return LifecycleInvocation(
        result=result,
        fit_invocation=fit_invocation,
        load_invocation=load_invocation,
        result_path=result_path,
        result_sha256=result_sha,
        manifest_path=manifest_path,
        manifest_sha256=manifest_sha,
    )
