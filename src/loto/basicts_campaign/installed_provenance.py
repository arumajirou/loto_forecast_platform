from __future__ import annotations

import base64
import hashlib
import importlib.metadata
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

EXPECTED_DISTRIBUTION_NAME = "BasicTS"
EXPECTED_DISTRIBUTION_VERSION = "1.1.0"
EXPECTED_IMPORT_NAME = "basicts"
EXPECTED_PACKAGE_INIT = "basicts/__init__.py"
EXPECTED_REPOSITORY_URL = "https://github.com/GestaltCogTeam/BasicTS"
EXPECTED_UPSTREAM_REVISION = "c2bb6e31e591167e84459775a21a62e70a5893ce"
COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")


class InstalledProvenanceError(RuntimeError):
    """Raised when installed BasicTS provenance is absent, unsafe, or unexpected."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_record_value(path: Path) -> str:
    digest = hashlib.sha256(path.read_bytes()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _normalise_distribution_name(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value).lower()


def _normalise_repository_url(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise InstalledProvenanceError("direct_url.url is missing")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        raise InstalledProvenanceError(f"unexpected BasicTS repository URL: {value!r}")
    if parsed.username or parsed.password or parsed.port or parsed.query or parsed.fragment:
        raise InstalledProvenanceError(f"unsafe BasicTS repository URL: {value!r}")
    path = parsed.path.rstrip("/")
    if path.endswith(".git"):
        path = path[:-4]
    normalised = f"https://github.com{path}"
    if normalised != EXPECTED_REPOSITORY_URL:
        raise InstalledProvenanceError(
            f"BasicTS repository mismatch: expected {EXPECTED_REPOSITORY_URL}, got {normalised}"
        )
    return normalised


def _distribution_files(
    distribution: importlib.metadata.Distribution,
) -> list[Any]:
    files = distribution.files
    if files is None:
        raise InstalledProvenanceError("BasicTS distribution file manifest is missing")
    return list(files)


def _record_integrity(
    entry: Any,
    path: Path,
    *,
    label: str,
) -> dict[str, Any]:
    record_hash = getattr(entry, "hash", None)
    mode = getattr(record_hash, "mode", None)
    value = getattr(record_hash, "value", None)
    if mode != "sha256" or not isinstance(value, str) or not value:
        raise InstalledProvenanceError(f"{label} RECORD SHA-256 is missing or unsupported")
    actual_value = _sha256_record_value(path)
    if value != actual_value:
        raise InstalledProvenanceError(f"{label} RECORD SHA-256 mismatch")

    recorded_size = getattr(entry, "size", None)
    if not isinstance(recorded_size, int) or recorded_size < 0:
        raise InstalledProvenanceError(f"{label} RECORD size is missing or invalid")
    actual_size = path.stat().st_size
    if recorded_size != actual_size:
        raise InstalledProvenanceError(f"{label} RECORD size mismatch")

    return {
        f"{label}_record_status": "PASS",
        f"{label}_record_hash_mode": mode,
        f"{label}_record_hash_value": value,
        f"{label}_record_size_bytes": recorded_size,
    }


def _load_direct_url(
    distribution: importlib.metadata.Distribution,
) -> tuple[dict[str, Any], str]:
    raw = distribution.read_text("direct_url.json")
    if raw is None:
        raise InstalledProvenanceError("BasicTS direct_url.json is missing")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InstalledProvenanceError("BasicTS direct_url.json is malformed") from exc
    if not isinstance(payload, dict):
        raise InstalledProvenanceError("BasicTS direct_url.json must contain an object")
    return payload, raw


def _distribution_direct_url(
    distribution: importlib.metadata.Distribution,
    raw: str,
) -> dict[str, Any]:
    candidates = [
        entry
        for entry in _distribution_files(distribution)
        if str(entry).replace("\\", "/").endswith(".dist-info/direct_url.json")
    ]
    if len(candidates) != 1:
        raise InstalledProvenanceError(
            f"BasicTS direct_url.json RECORD entry mismatch: expected one, got {len(candidates)}"
        )
    entry = candidates[0]
    direct_url_path = Path(distribution.locate_file(entry))
    if direct_url_path.is_symlink() or direct_url_path.parent.is_symlink():
        raise InstalledProvenanceError("BasicTS direct_url.json path is a symbolic link")
    if not direct_url_path.is_file():
        raise InstalledProvenanceError("BasicTS direct_url.json file is missing")
    resolved = direct_url_path.resolve(strict=True)
    if resolved.read_text(encoding="utf-8") != raw:
        raise InstalledProvenanceError(
            "BasicTS direct_url.json metadata text differs from the RECORD file"
        )
    return {
        "direct_url_record_entry": str(entry).replace("\\", "/"),
        "direct_url_record_path": str(resolved),
        **_record_integrity(entry, resolved, label="direct_url"),
    }


def _distribution_package_init(
    distribution: importlib.metadata.Distribution,
) -> tuple[Path, str, dict[str, Any]]:
    candidates = [
        entry
        for entry in _distribution_files(distribution)
        if str(entry).replace("\\", "/") == EXPECTED_PACKAGE_INIT
    ]
    if len(candidates) != 1:
        raise InstalledProvenanceError(
            "BasicTS distribution package entry mismatch: "
            f"expected one {EXPECTED_PACKAGE_INIT}, got {len(candidates)}"
        )
    entry = candidates[0]
    package_init = Path(distribution.locate_file(entry))
    if package_init.is_symlink() or package_init.parent.is_symlink():
        raise InstalledProvenanceError("BasicTS distribution package path is a symbolic link")
    if not package_init.is_file():
        raise InstalledProvenanceError("BasicTS distribution package __init__.py is missing")
    resolved = package_init.resolve(strict=True)
    return (
        resolved,
        EXPECTED_PACKAGE_INIT,
        _record_integrity(entry, resolved, label="package_init"),
    )


def _provider_distributions() -> list[str]:
    providers = importlib.metadata.packages_distributions().get(EXPECTED_IMPORT_NAME)
    if not isinstance(providers, list) or len(providers) != 1:
        raise InstalledProvenanceError(
            "BasicTS import-to-distribution mapping is missing or ambiguous"
        )
    if not all(isinstance(item, str) and item for item in providers):
        raise InstalledProvenanceError("BasicTS import provider mapping is invalid")
    expected = _normalise_distribution_name(EXPECTED_DISTRIBUTION_NAME)
    if _normalise_distribution_name(providers[0]) != expected:
        raise InstalledProvenanceError(
            "BasicTS import provider mismatch: "
            f"expected {EXPECTED_DISTRIBUTION_NAME}, got {providers[0]!r}"
        )
    return providers


def _find_import_spec() -> importlib.machinery.ModuleSpec:
    try:
        spec = importlib.util.find_spec(EXPECTED_IMPORT_NAME)
    except (ImportError, AttributeError, ValueError) as exc:
        raise InstalledProvenanceError("cannot resolve BasicTS import spec") from exc
    if spec is None:
        raise InstalledProvenanceError("BasicTS import spec origin is missing")
    return spec


def _spec_origin(spec: importlib.machinery.ModuleSpec) -> str:
    origin = spec.origin
    if not isinstance(origin, str) or not origin:
        raise InstalledProvenanceError("BasicTS import spec origin is missing")
    if origin in {"built-in", "frozen"}:
        raise InstalledProvenanceError("BasicTS import spec is not a filesystem package")
    return origin


def _resolve_import_origin(origin: str, package_init: Path) -> Path:
    import_origin = Path(origin)
    if import_origin.is_symlink() or import_origin.parent.is_symlink():
        raise InstalledProvenanceError("BasicTS import origin is a symbolic link")
    if not import_origin.is_file():
        raise InstalledProvenanceError("BasicTS import origin is not a regular file")
    resolved_origin = import_origin.resolve(strict=True)
    if resolved_origin != package_init:
        raise InstalledProvenanceError(
            f"BasicTS import origin is shadowed: expected {package_init}, got {resolved_origin}"
        )
    return resolved_origin


def _resolve_search_location(location: str) -> Path:
    if not isinstance(location, str) or not location:
        raise InstalledProvenanceError("BasicTS package search location is invalid")
    path = Path(location)
    if path.is_symlink():
        raise InstalledProvenanceError("BasicTS package search location is a symbolic link")
    if not path.is_dir():
        raise InstalledProvenanceError("BasicTS package search location is missing")
    return path.resolve(strict=True)


def _resolve_search_locations(
    spec: importlib.machinery.ModuleSpec,
    package_init: Path,
) -> list[Path]:
    locations = spec.submodule_search_locations
    if locations is None:
        raise InstalledProvenanceError("BasicTS import spec is not a package")
    resolved_locations: list[Path] = []
    for location in locations:
        resolved_locations.append(_resolve_search_location(location))
    if resolved_locations != [package_init.parent]:
        raise InstalledProvenanceError(
            "BasicTS package search locations differ from the installed distribution"
        )
    return resolved_locations


def _verify_loaded_module(package_init: Path) -> bool:
    loaded = sys.modules.get(EXPECTED_IMPORT_NAME)
    if loaded is None:
        return False
    loaded_file = getattr(loaded, "__file__", None)
    if not isinstance(loaded_file, str) or not loaded_file:
        raise InstalledProvenanceError("loaded BasicTS module file is missing")
    loaded_path = Path(loaded_file)
    if loaded_path.is_symlink() or not loaded_path.is_file():
        raise InstalledProvenanceError("loaded BasicTS module file is unsafe")
    if loaded_path.resolve(strict=True) != package_init:
        raise InstalledProvenanceError("loaded BasicTS module is shadowed")
    return True


def _verify_import_origin(
    distribution: importlib.metadata.Distribution,
) -> dict[str, Any]:
    package_init, package_entry, record = _distribution_package_init(distribution)
    providers = _provider_distributions()
    spec = _find_import_spec()
    resolved_origin = _resolve_import_origin(_spec_origin(spec), package_init)
    resolved_locations = _resolve_search_locations(spec, package_init)
    module_already_loaded = _verify_loaded_module(package_init)
    return {
        "import_origin_status": "PASS",
        "import_name": EXPECTED_IMPORT_NAME,
        "import_provider_distributions": providers,
        "distribution_package_entry": package_entry,
        "distribution_package_init": str(package_init),
        "import_spec_origin": str(resolved_origin),
        "import_submodule_search_locations": [str(location) for location in resolved_locations],
        "import_origin_sha256": _sha256(package_init),
        "module_already_loaded": module_already_loaded,
        **record,
    }


def _distribution_identity(
    distribution: importlib.metadata.Distribution,
) -> tuple[str, str]:
    distribution_name = distribution.metadata.get("Name")
    if distribution_name != EXPECTED_DISTRIBUTION_NAME:
        raise InstalledProvenanceError(
            "BasicTS distribution name mismatch: "
            f"expected {EXPECTED_DISTRIBUTION_NAME}, got {distribution_name!r}"
        )
    if distribution.version != EXPECTED_DISTRIBUTION_VERSION:
        raise InstalledProvenanceError(
            "BasicTS distribution version mismatch: "
            f"expected {EXPECTED_DISTRIBUTION_VERSION}, got {distribution.version!r}"
        )
    return distribution_name, distribution.version


def _verify_vcs_provenance(payload: dict[str, Any]) -> tuple[str, str, str, Any]:
    if "dir_info" in payload or "archive_info" in payload:
        raise InstalledProvenanceError("BasicTS provenance is not a non-editable VCS install")
    if payload.get("subdirectory") is not None:
        raise InstalledProvenanceError("BasicTS provenance unexpectedly uses a subdirectory")

    repository = _normalise_repository_url(payload.get("url"))
    vcs_info = payload.get("vcs_info")
    if not isinstance(vcs_info, dict):
        raise InstalledProvenanceError("BasicTS direct_url.json lacks vcs_info")
    vcs = vcs_info.get("vcs")
    if vcs != "git":
        raise InstalledProvenanceError(f"BasicTS VCS mismatch: expected git, got {vcs!r}")

    commit_id = vcs_info.get("commit_id")
    if not isinstance(commit_id, str) or COMMIT_PATTERN.fullmatch(commit_id) is None:
        raise InstalledProvenanceError("BasicTS commit_id is invalid")
    if commit_id != EXPECTED_UPSTREAM_REVISION:
        raise InstalledProvenanceError(
            f"BasicTS commit mismatch: expected {EXPECTED_UPSTREAM_REVISION}, got {commit_id}"
        )

    requested_revision = vcs_info.get("requested_revision")
    if requested_revision != EXPECTED_UPSTREAM_REVISION:
        raise InstalledProvenanceError(
            "BasicTS requested_revision mismatch: "
            f"expected {EXPECTED_UPSTREAM_REVISION}, got {requested_revision!r}"
        )

    return repository, vcs, commit_id, requested_revision


def _build_installed_provenance_result(
    distribution: importlib.metadata.Distribution,
    distribution_name: str,
    vcs_provenance: tuple[str, str, str, Any],
    raw: str,
) -> dict[str, Any]:
    repository, vcs, commit_id, requested_revision = vcs_provenance
    return {
        "installed_provenance_status": "PASS",
        "installed_record_integrity_status": "PASS",
        "distribution_name": distribution_name,
        "distribution_version": distribution.version,
        "direct_url_repository": repository,
        "direct_url_vcs": vcs,
        "direct_url_commit_id": commit_id,
        "direct_url_requested_revision": requested_revision,
        "direct_url_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        **_distribution_direct_url(distribution, raw),
        **_verify_import_origin(distribution),
    }


def verify_installed_basicts_provenance() -> dict[str, Any]:
    """Verify installed BasicTS Git provenance, RECORD integrity, and import origin."""

    try:
        distribution = importlib.metadata.distribution(EXPECTED_DISTRIBUTION_NAME)
    except importlib.metadata.PackageNotFoundError as exc:
        raise InstalledProvenanceError("BasicTS is not installed") from exc

    distribution_name, _distribution_version = _distribution_identity(distribution)
    payload, raw = _load_direct_url(distribution)
    vcs_provenance = _verify_vcs_provenance(payload)
    return _build_installed_provenance_result(distribution, distribution_name, vcs_provenance, raw)
