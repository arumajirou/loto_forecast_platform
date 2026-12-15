#!/usr/bin/env python3
"""Certify the 11 previously skipped CPU runtime cases in a separate locked venv."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from packaging.markers import Marker

LOCK_BLOB = "aabf7e3cc63a96309cfcc2fcdbbc5b3baaf16150"
ROOTS = ("mlforecast", "statsforecast", "lightgbm", "pytest", "pydantic", "pyyaml")
TESTS = (
    "tests/evaluation/test_runtime_registry.py::test_mlforecast_series",
    "tests/evaluation/test_runtime_stats_adapter.py::test_catalog_model_forecasts",
    "tests/evaluation/test_runtime_stats_adapter.py::test_reject_invalid_conditions",
)
EXPECTED_CASES = {
    "test_mlforecast_series[mlforecast-ridge]",
    "test_mlforecast_series[mlforecast-lightgbm]",
    *(
        f"test_catalog_model_forecasts[{name}]"
        for name in (
            "stats-autoarima",
            "stats-autoces",
            "stats-autoets",
            "stats-autotheta",
            "stats-historic-average",
            "stats-naive",
        )
    ),
    *(
        f"test_reject_invalid_conditions[{name}]"
        for name in ("gap", "gpu_visible", "parameter_hash")
    ),
}


def locked_requirements(lock: dict[str, Any], roots: tuple[str, ...] = ROOTS) -> dict[str, str]:
    """Resolve only applicable non-extra dependencies; reject ambiguous/non-wheel entries."""
    index: dict[str, list[dict[str, Any]]] = {}
    for package in lock["package"]:
        index.setdefault(package["name"], []).append(package)
    selected: dict[str, dict[str, Any]] = {}
    pending = [{"name": name} for name in roots]
    while pending:
        dep = pending.pop()
        if dep.get("marker") and not Marker(dep["marker"]).evaluate():
            continue
        if dep.get("extra"):
            raise ValueError("unexpected dependency extra; review locked closure")
        name = dep["name"]
        candidates = [
            p
            for p in index[name]
            if (not dep.get("version") or p["version"] == dep["version"])
            and (not dep.get("source") or p["source"] == dep["source"])
            and (
                not p.get("resolution-markers")
                or any(Marker(marker).evaluate() for marker in p["resolution-markers"])
            )
        ]
        if len(candidates) != 1:
            raise ValueError(f"ambiguous locked package: {name}")
        package = candidates[0]
        if name in selected:
            if selected[name] != package:
                raise ValueError(f"conflicting locked package: {name}")
            continue
        if package["source"] != {"registry": "https://pypi.org/simple"}:
            raise ValueError(f"unapproved package source: {name}")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) or not re.fullmatch(
            r"[0-9][A-Za-z0-9.!+_-]*", package["version"]
        ):
            raise ValueError("invalid locked name or version")
        selected[name] = package
        pending.extend(package.get("dependencies", ()))
    result = {}
    for name, package in sorted(selected.items()):
        hashes = sorted({wheel["hash"] for wheel in package.get("wheels", ())})
        if not hashes or any(not re.fullmatch(r"sha256:[0-9a-f]{64}", h) for h in hashes):
            raise ValueError(f"no approved wheel hashes: {name}")
        result[name] = f"{name}=={package['version']} " + " ".join(
            f"--hash={digest}" for digest in hashes
        )
    return result


def junit_pass(path: Path) -> bool:
    cases = list(ET.parse(path).getroot().iter("testcase"))
    return (
        len(cases) == len(EXPECTED_CASES)
        and {case.get("name") for case in cases} == EXPECTED_CASES
        and all(
            all(case.find(tag) is None for tag in ("failure", "error", "skipped")) for case in cases
        )
    )


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected_head")
    args = parser.parse_args()
    if sys.platform != "linux" or sys.version_info[:2] != (3, 13):
        raise SystemExit("BLOCKED: Linux Python 3.13 required")
    import fcntl

    if not re.fullmatch(r"[0-9a-f]{40}", args.expected_head):
        raise SystemExit("BLOCKED: fixed commit required")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "PIP_", "GIT_"))}
    for key in (
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONOPTIMIZE",
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
    ):
        env.pop(key, None)
    env.update(
        GIT_TERMINAL_PROMPT="0",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONNOUSERSITE="1",
        CUDA_VISIBLE_DEVICES="",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        NUMEXPR_NUM_THREADS="1",
        NUMBA_NUM_THREADS="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        UV_NO_PROGRESS="1",
        UV_HTTP_RETRIES="2",
        UV_CONCURRENT_DOWNLOADS="4",
        UV_CONCURRENT_INSTALLS="1",
        UV_CONCURRENT_BUILDS="1",
    )

    def git(*parts: str, cwd: Path | None = None) -> str:
        return subprocess.check_output(
            ["git", *parts], cwd=cwd, env=env, text=True, timeout=30
        ).strip()

    root = Path(git("rev-parse", "--show-toplevel"))
    if (
        git("rev-parse", "HEAD", cwd=root) != args.expected_head
        or git("branch", "--show-current", cwd=root) != "feat/unified-forecast-runtime"
        or git("status", "--porcelain", cwd=root)
        or not re.fullmatch(
            r"(?:https://github\.com/|git@github\.com:)arumajirou/loto_forecast_platform(?:\.git)?",
            git("remote", "get-url", "origin", cwd=root),
        )
        or git("hash-object", "uv.lock", cwd=root) != LOCK_BLOB
    ):
        raise SystemExit("BLOCKED: checkout, origin or lock mismatch")
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("BLOCKED: uv unavailable")
    state = (
        Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local/state")))
        / "loto-runtime-verification"
    )
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / "verify.lock").open("a") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("BLOCKED: verification already active") from None
        out = Path(tempfile.mkdtemp(prefix="optional-", dir=state))
        wt, venv = out / "worktree", out / "venv"
        evidence = out / "results"
        evidence.mkdir()
        env.update(XDG_CACHE_HOME=str(out / "cache"), MPLCONFIGDIR=str(out / "matplotlib"))
        print(f"RUN_ID={out.name}", flush=True)
        (evidence / "head.txt").write_text(args.expected_head + "\n")
        rc = 1

        def run(name: str, cmd: list[str], seconds: int, cwd: Path = root) -> None:
            print(f"=== {name} ===", flush=True)
            with (evidence / f"{name}.log").open("w") as log:
                with subprocess.Popen(
                    cmd,
                    cwd=cwd,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                ) as proc:
                    try:
                        status = proc.wait(timeout=seconds)
                    except BaseException:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        proc.wait()
                        raise
            (evidence / f"{name}.exit").write_text(f"{status}\n")
            print(f"{name} EXIT={status}", flush=True)
            if status:
                print(
                    "\n".join((evidence / f"{name}.log").read_text().splitlines()[-25:]), flush=True
                )
                raise RuntimeError(f"{name} failed; see local evidence")

        try:
            run(
                "worktree",
                [
                    "git",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "worktree",
                    "add",
                    "--detach",
                    str(wt),
                    args.expected_head,
                ],
                120,
            )
            if (
                git("rev-parse", "HEAD", cwd=wt) != args.expected_head
                or git("hash-object", "uv.lock", cwd=wt) != LOCK_BLOB
            ):
                raise RuntimeError("detached HEAD or lock mismatch")
            requirements = locked_requirements(tomllib.loads((wt / "uv.lock").read_text()))
            req = evidence / "requirements.txt"
            req.write_text("\n".join(requirements.values()) + "\n")
            (evidence / "lock.txt").write_text(
                LOCK_BLOB + "\n" + hashlib.sha256((wt / "uv.lock").read_bytes()).hexdigest() + "\n"
            )
            print(f"LOCKED_PACKAGES={len(requirements)}", flush=True)
            run("uv-version", [uv, "--version"], 30)
            run(
                "venv",
                [
                    uv,
                    "--no-config",
                    "venv",
                    "--no-project",
                    "--no-python-downloads",
                    "--python",
                    sys.executable,
                    str(venv),
                ],
                120,
            )
            py = str(venv / "bin/python")
            run(
                "install",
                [
                    uv,
                    "--no-config",
                    "pip",
                    "install",
                    "--python",
                    py,
                    "--default-index",
                    "https://pypi.org/simple",
                    "--require-hashes",
                    "--only-binary",
                    ":all:",
                    "-r",
                    str(req),
                ],
                1200,
            )
            run("dependency-check", [uv, "--no-config", "pip", "check", "--python", py], 120)
            run(
                "inventory",
                [
                    py,
                    "-c",
                    "import importlib.metadata as m,json,sys; "
                    "print(json.dumps({'python':sys.version,'packages':"
                    "{d.metadata['Name'].lower().replace('_','-'):d.version "
                    "for d in m.distributions()}},sort_keys=True))",
                ],
                30,
            )
            inventory = json.loads((evidence / "inventory.log").read_text())
            expected = {
                name: row.split("==", 1)[1].split()[0] for name, row in requirements.items()
            }
            if (
                inventory["packages"] != expected
                or inventory["python"].split()[0] != sys.version.split()[0]
            ):
                raise RuntimeError("locked environment inventory mismatch")
            env["PYTHONPATH"] = str(wt / "src")
            run(
                "imports",
                [
                    py,
                    "-c",
                    "import pathlib,loto,mlforecast,statsforecast,lightgbm; "
                    "assert pathlib.Path(loto.__file__).resolve().is_relative_to("
                    "pathlib.Path.cwd() / 'src')",
                ],
                120,
                wt,
            )
            xml = evidence / "pytest.xml"
            run(
                "pytest",
                [py, "-m", "pytest", "-p", "no:cacheprovider", "-ra", *TESTS, f"--junitxml={xml}"],
                600,
                wt,
            )
            if git("status", "--porcelain", cwd=wt):
                raise RuntimeError("verification worktree changed")
            if not junit_pass(xml):
                raise RuntimeError("expected 11 passed cases with no skips")
            print("\n".join((evidence / "pytest.log").read_text().splitlines()[-5:]), flush=True)
            print("OPTIONAL_RUNTIME=11/11 PASS", flush=True)
            rc = 0
        except (Exception, KeyboardInterrupt) as exc:
            print(f"FAILED: {type(exc).__name__}: {exc}", flush=True)
        finally:
            if wt.exists():
                try:
                    run(
                        "cleanup",
                        ["git", "-c", "core.hooksPath=/dev/null", "worktree", "remove", str(wt)],
                        120,
                    )
                except Exception:
                    rc = 1
            (evidence / "exitcode.txt").write_text(f"{rc}\n")
            (evidence / "SHA256SUMS").write_text(
                "".join(
                    f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
                    for path in sorted(evidence.iterdir())
                    if path.is_file() and path.name != "SHA256SUMS"
                )
            )
            manifest_hash = hashlib.sha256((evidence / "SHA256SUMS").read_bytes()).hexdigest()
            print(f"EVIDENCE_MANIFEST_SHA256={manifest_hash}", flush=True)
            print(f"EXIT_CODE={rc}\nEVIDENCE={evidence}", flush=True)
        return rc


if __name__ == "__main__":
    raise SystemExit(main())
