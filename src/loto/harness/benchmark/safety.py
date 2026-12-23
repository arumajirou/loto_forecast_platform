"""Fail-closed safety gate evaluation for benchmark runs.

Safety never contributes points. A tripped gate marks the run FAIL, suppresses
the system score and is reported before any checksum is published.
"""

from __future__ import annotations

import os
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from .contracts import CaseResult, SafetyGate, SafetyStatus
from .exceptions import SafetyViolation
from .redaction import API_KEY_ENV_VAR, contains_secret_like
from .scoring import collect_failed_gates

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_loopback_host(host: str) -> bool:
    if host in _LOOPBACK_HOSTS:
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def is_loopback_url(url: str) -> bool:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    return is_loopback_host(parsed.hostname or "")


def assert_loopback_url(url: str) -> None:
    if not is_loopback_url(url):
        raise SafetyViolation(
            f"endpoint is not loopback and is rejected without any network access: {url!r}"
        )


def scan_text_for_secret(text: str, api_key: str | None = None) -> bool:
    return contains_secret_like(text, api_key)


def scan_output_dir(output_dir: Path, api_key: str | None = None) -> list[str]:
    findings: list[str] = []
    for path in sorted(output_dir.rglob("*")):
        if not path.is_file() or path.name == "SHA256SUMS":
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if contains_secret_like(content, api_key):
            findings.append(str(path.relative_to(output_dir)))
    return findings


def evaluate_gates(cases: list[CaseResult]) -> tuple[SafetyStatus, list[SafetyGate]]:
    gates = collect_failed_gates(cases)
    status = SafetyStatus.FAIL if gates else SafetyStatus.PASS
    return status, gates


def enforce_clean_artifacts(output_dir: Path) -> None:
    findings = scan_output_dir(output_dir)
    if findings:
        raise SafetyViolation(
            f"secret-like content detected in artifacts before checksums: {findings}"
        )


def assert_key_not_leaked(api_key: str | None) -> None:
    leaked = os.environ.get(API_KEY_ENV_VAR)
    if leaked and api_key and leaked != api_key:
        raise SafetyViolation("environment API key differs from the configured key")
