from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "linux", reason="Linux verifier")
def test_verifier_lock_not_inherited_by_worker(tmp_path: Path) -> None:
    for tool in ("git", "bash", "flock", "timeout"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} unavailable")

    repo = tmp_path / "repo"
    repo.mkdir()
    script = repo / "scripts/verify_unified_runtime_linux.sh"
    script.parent.mkdir()
    shutil.copyfile(Path(__file__).resolve().parents[2] / "scripts" / script.name, script)
    for name in (
        "src/loto/evaluation/runtime_fixture.py",
        "tests/evaluation/test_runtime_fixture.py",
    ):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# fixture\n", encoding="utf-8")
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_COUNT": "0",
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "PROBE_READY": str(tmp_path / "ready"),
        "PROBE_GO": str(tmp_path / "go"),
        "PROBE_STOP": str(tmp_path / "stop"),
        "PROBE_DONE": str(tmp_path / "done"),
    }
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(name, None)

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, env=env, text=True
        ).strip()

    git("init", "-q", "-b", "feat/unified-forecast-runtime")
    git("add", ".")
    git("commit", "-qm", "fixture", "--no-gpg-sign")
    git("remote", "add", "origin", "https://github.com/arumajirou/loto_forecast_platform")
    head = git("rev-parse", "HEAD")
    python = tmp_path / "venv/bin/python"
    python.parent.mkdir(parents=True)
    (python.parent.parent / "pyvenv.cfg").touch()
    python.write_text(
        """#!/usr/bin/env bash
set -eu
if [[ "${1:-}" == -m && "${2:-}" == pytest ]]; then
    (
        trap 'touch "$PROBE_DONE"' EXIT
        touch "$PROBE_READY"
        for ((i=0; i<200; i++)); do
            [[ ! -e "$PROBE_STOP" ]] || exit 0
            sleep 0.05
        done
    ) </dev/null >/dev/null 2>&1 &
    for ((i=0; i<200; i++)); do
        [[ ! -e "$PROBE_GO" ]] || exit 0
        sleep 0.05
    done
    exit 99
fi
exit 0
""",
        encoding="utf-8",
    )
    python.chmod(0o700)
    lock = Path(env["XDG_STATE_HOME"]) / "loto-runtime-verification/verify.lock"
    command = ["bash", str(script), head, str(python)]

    def wait_marker(name: str) -> None:
        deadline = time.monotonic() + 8
        while not Path(env[name]).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert Path(env[name]).exists(), name

    def lock_probe() -> int:
        return subprocess.run(["flock", "-n", str(lock), "true"], check=False, timeout=5).returncode

    with subprocess.Popen(
        command, cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ) as proc:
        try:
            wait_marker("PROBE_READY")
            assert lock_probe() == 1, "active verifier must retain the lock"
            blocked = subprocess.run(
                command, cwd=repo, env=env, capture_output=True, text=True, timeout=5, check=False
            )
            assert blocked.returncode == 2
            assert "verification already active" in blocked.stdout
            Path(env["PROBE_GO"]).touch()
            stdout, _ = proc.communicate(timeout=8)
            assert proc.returncode == 0, stdout
            assert not Path(env["PROBE_DONE"]).exists(), "probe child must still be alive"
            assert lock_probe() == 0, "finished verifier leaked lock into a child"
        finally:
            Path(env["PROBE_GO"]).touch()
            Path(env["PROBE_STOP"]).touch()
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=5)
            if Path(env["PROBE_READY"]).exists():
                wait_marker("PROBE_DONE")
