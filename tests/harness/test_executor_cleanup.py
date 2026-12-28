from __future__ import annotations

import asyncio
import os
import shutil
import signal
import sys
from pathlib import Path

import pytest

from loto.harness.errors import UnsafeOperation
from loto.harness.loop import workspace
from loto.harness.loop.workspace import SafeCommandRunner

CHILD = """
import signal, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print('child-ready', flush=True)
Path(sys.argv[1]).write_text('ready')
time.sleep(30)
"""
PARENT = """
import os, subprocess, sys, time
from pathlib import Path
ready = Path(sys.argv[1] + '.ready')
child = subprocess.Popen([sys.executable, '-S', '-c', sys.argv[2], str(ready)])
Path(sys.argv[1]).write_text(f'{os.getpid()} {child.pid}')
for _ in range(400):
    if ready.exists():
        break
    time.sleep(0.01)
else:
    raise RuntimeError('child startup failed')
print('parent-ready', flush=True)
if sys.argv[3] == 'wait':
    time.sleep(30)
"""


def live(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):  # gone before the open, or before the read
        return False
    return state not in {"Z", "X"}


def pids(path: Path) -> tuple[int, int]:
    first, second = path.read_text().split()
    return int(first), int(second)


def cleanup(path: Path) -> None:
    if path.exists():
        parent, child = pids(path)
        if live(parent) or live(child):
            try:
                os.killpg(parent, signal.SIGKILL)
            except ProcessLookupError:
                pass


async def wait_for_exit(path: Path) -> None:
    for _ in range(100):
        if path.exists() and not any(live(pid) for pid in pids(path)):
            return
        await asyncio.sleep(0.01)
    pytest.fail("fixture process group still running")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux process group and procfs fixture")
@pytest.mark.parametrize("parent_mode", ["wait", "exit"])
def test_timeout_reaps_owned_group_and_preserves_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, parent_mode: str
) -> None:
    monkeypatch.setattr(workspace, "_TERMINATION_GRACE_SECONDS", 0.2, raising=False)
    path = tmp_path / "pids"
    runner = SafeCommandRunner(
        [str(tmp_path)],
        allowed_commands=[(sys.executable, "-S", "-c", PARENT, str(path), CHILD, parent_mode)],
    )

    async def run() -> None:
        result = await asyncio.wait_for(
            runner.run(
                [sys.executable, "-S", "-c", PARENT, str(path), CHILD, parent_mode],
                cwd=str(tmp_path),
                timeout=3,
            ),
            timeout=7,
        )
        assert result.timed_out and result.exit_code == 124
        assert "parent-ready" in result.stdout
        assert "child-ready" in result.stdout
        await wait_for_exit(path)

    try:
        asyncio.run(run())
    finally:
        cleanup(path)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux process group and procfs fixture")
def test_cancel_reaps_owned_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workspace, "_TERMINATION_GRACE_SECONDS", 0.2, raising=False)
    path = tmp_path / "pids"
    runner = SafeCommandRunner(
        [str(tmp_path)],
        allowed_commands=[(sys.executable, "-S", "-c", PARENT, str(path), CHILD, "wait")],
    )

    async def run() -> None:
        task = asyncio.create_task(
            runner.run(
                [sys.executable, "-S", "-c", PARENT, str(path), CHILD, "wait"],
                cwd=str(tmp_path),
                timeout=10,
            )
        )
        ready = path.with_suffix(".ready")
        for _ in range(400):
            if ready.exists():
                break
            await asyncio.sleep(0.01)
        assert path.exists() and ready.exists()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=3)
        await wait_for_exit(path)

    try:
        asyncio.run(run())
    finally:
        cleanup(path)


@pytest.mark.parametrize("timeout", [0, -1])
def test_nonpositive_timeout_rejected_before_spawn(tmp_path: Path, timeout: int) -> None:
    path = tmp_path / "unexpected"
    runner = SafeCommandRunner([str(tmp_path)])
    with pytest.raises(UnsafeOperation):
        asyncio.run(
            runner.run(
                [sys.executable, "-c", "from pathlib import Path; Path('unexpected').touch()"],
                cwd=str(tmp_path),
                timeout=timeout,
            )
        )
    assert not path.exists()


def test_normal_nonzero_exit_and_both_streams(tmp_path: Path) -> None:
    result = asyncio.run(
        SafeCommandRunner(
            [str(tmp_path)],
            allowed_commands=[
                (
                    sys.executable,
                    "-c",
                    "import sys; print('out'); print('err', file=sys.stderr); sys.exit(7)",
                )
            ],
        ).run(
            [
                sys.executable,
                "-c",
                "import sys; print('out'); print('err', file=sys.stderr); sys.exit(7)",
            ],
            cwd=str(tmp_path),
        )
    )
    assert not result.timed_out and result.exit_code == 7
    assert result.stdout.strip() == "out"
    assert result.stderr.strip() == "err"


def test_environment_allowlist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SYNTHETIC_PRIVATE_CANARY", "fixture-only")
    runner = SafeCommandRunner(
        [str(tmp_path)],
        allowed_commands=[
            (sys.executable, "-c", "import os; print(os.getenv('SYNTHETIC_PRIVATE_CANARY'))"),
            (sys.executable, "-c", "pass"),
        ],
    )
    result = asyncio.run(
        runner.run(
            [sys.executable, "-c", "import os; print(os.getenv('SYNTHETIC_PRIVATE_CANARY'))"],
            cwd=str(tmp_path),
        )
    )
    assert result.exit_code == 0
    assert result.stdout.strip() == "None"
    with pytest.raises(UnsafeOperation):
        asyncio.run(
            runner.run(
                [sys.executable, "-c", "pass"],
                cwd=str(tmp_path),
                env={"SYNTHETIC_PRIVATE_CANARY": "fixture-only"},
            )
        )


def test_bounded_output(tmp_path: Path) -> None:
    runner = SafeCommandRunner(
        [str(tmp_path)],
        output_limit=128,
        allowed_commands=[
            (
                sys.executable,
                "-c",
                "import sys; print('a'*200000); print('b'*200000, file=sys.stderr)",
            ),
        ],
    )
    result = asyncio.run(
        runner.run(
            [
                sys.executable,
                "-c",
                "import sys; print('a'*200000); print('b'*200000, file=sys.stderr)",
            ],
            cwd=str(tmp_path),
        )
    )
    assert result.exit_code == 0
    assert result.stdout == "a" * 128
    assert result.stderr == "b" * 128
    assert result.stdout_truncated and result.stderr_truncated


def test_exact_argv_rejects_unapproved_command(tmp_path: Path) -> None:
    runner = SafeCommandRunner(
        [str(tmp_path)],
        allowed_commands=[(sys.executable, "-c", "pass")],
    )
    with pytest.raises(UnsafeOperation, match="argv allowlist"):
        asyncio.run(
            runner.run(
                [sys.executable, "-c", "pass", "extra"],
                cwd=str(tmp_path),
            )
        )


def test_changed_executable_rejected(tmp_path: Path) -> None:
    target = tmp_path / ("fixture.exe" if os.name == "nt" else "fixture")
    shutil.copy2(sys.executable, target)
    command = (str(target), "-c", "pass")
    runner = SafeCommandRunner([str(tmp_path)], allowed_commands=[command])
    with target.open("ab") as stream:
        stream.write(b"fixture modification")
    with pytest.raises(UnsafeOperation, match="identity changed"):
        asyncio.run(runner.run(list(command), cwd=str(tmp_path)))


def test_relative_trusted_path_rejected(tmp_path: Path) -> None:
    with pytest.raises(UnsafeOperation, match="absolute directories"):
        SafeCommandRunner([str(tmp_path)], trusted_path=".")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux process group fixture")
def test_repeated_cancellation_waits_for_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(workspace, "_TERMINATION_GRACE_SECONDS", 0.2)
    path = tmp_path / "pids"
    command = (sys.executable, "-S", "-c", PARENT, str(path), CHILD, "wait")
    runner = SafeCommandRunner([str(tmp_path)], allowed_commands=[command])

    async def run() -> None:
        task = asyncio.create_task(runner.run(list(command), cwd=str(tmp_path)))
        try:
            for _ in range(400):
                if path.with_suffix(".ready").exists():
                    break
                await asyncio.sleep(0.01)
            assert path.with_suffix(".ready").exists()
            for _ in range(5):
                task.cancel()
                await asyncio.sleep(0.02)
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=3)
            await wait_for_exit(path)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    try:
        asyncio.run(run())
    finally:
        cleanup(path)


def test_cancel_during_spawn_collects_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = (sys.executable, "-c", "import time; time.sleep(30)")
    runner = SafeCommandRunner([str(tmp_path)], allowed_commands=[command])
    original = asyncio.create_subprocess_exec

    async def run() -> None:
        spawned = asyncio.Event()
        release = asyncio.Event()
        processes: list[asyncio.subprocess.Process] = []

        async def delayed_spawn(*args, **kwargs):
            process = await original(*args, **kwargs)
            processes.append(process)
            spawned.set()
            await release.wait()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed_spawn)
        task = asyncio.create_task(runner.run(list(command), cwd=str(tmp_path)))
        try:
            await asyncio.wait_for(spawned.wait(), timeout=5)
            task.cancel()
            await asyncio.sleep(0)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=12)
            assert processes[0].returncode is not None
        finally:
            release.set()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            for process in processes:
                if process.returncode is None:
                    process.kill()
                    await process.wait()

    asyncio.run(run())


def test_spawn_time_counts_toward_execution_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = (sys.executable, "-c", "import time; time.sleep(30)")
    runner = SafeCommandRunner([str(tmp_path)], allowed_commands=[command])
    original = asyncio.create_subprocess_exec

    async def delayed_spawn(*args, **kwargs):
        await asyncio.sleep(1.1)
        return await original(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed_spawn)
    result = asyncio.run(runner.run(list(command), cwd=str(tmp_path), timeout=1))
    assert result.timed_out
    assert result.exit_code == 124


def test_spawn_cleanup_deadline_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = (sys.executable, "-c", "pass")
    runner = SafeCommandRunner([str(tmp_path)], allowed_commands=[command])
    monkeypatch.setattr(workspace, "_TERMINATION_GRACE_SECONDS", 0.1)

    async def stalled_spawn(*args, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", stalled_spawn)
    with pytest.raises(UnsafeOperation, match="spawn cleanup deadline"):
        asyncio.run(runner.run(list(command), cwd=str(tmp_path), timeout=1))
