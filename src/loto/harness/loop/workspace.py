from __future__ import annotations

import asyncio
import os
import re
import signal
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..errors import UnsafeOperation
from ..security import ensure_allowed_path, sha256_bytes


_TERMINATION_GRACE_SECONDS = 5.0


@dataclass(frozen=True)
class CommandResult:
    args: tuple[str, ...]
    cwd: str
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool

    @property
    def signature(self) -> str:
        payload = f"{self.exit_code}\n{self.stderr[-4000:]}\n{self.stdout[-4000:]}".encode()
        return sha256_bytes(payload)


class SafeCommandRunner:
    def __init__(self, allowed_roots: list[str], default_timeout: int = 300) -> None:
        self.allowed_roots = allowed_roots
        self.default_timeout = default_timeout

    async def run(
        self,
        args: list[str],
        *,
        cwd: str,
        timeout: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandResult:
        if not args or not args[0]:
            raise UnsafeOperation("empty command")
        effective_timeout = self.default_timeout if timeout is None else timeout
        if effective_timeout <= 0:
            raise UnsafeOperation("command timeout must be positive")
        resolved_cwd = ensure_allowed_path(cwd, self.allowed_roots)
        process_env = os.environ.copy()
        if env:
            process_env.update(env)
        process = await asyncio.create_subprocess_exec(
            *args,
            cwd=resolved_cwd,
            env=process_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        communication = asyncio.create_task(process.communicate())

        def stop_owned_processes(*, force: bool) -> None:
            try:
                if os.name == "posix":
                    # start_new_session gives this invocation its own process group.
                    os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)
                elif process.returncode is None:
                    if force:
                        process.kill()
                    else:
                        process.terminate()
            except ProcessLookupError:
                pass

        async def stop_and_collect() -> tuple[bytes, bytes]:
            stop_owned_processes(force=False)
            try:
                output = await asyncio.wait_for(
                    asyncio.shield(communication), timeout=_TERMINATION_GRACE_SECONDS
                )
            except TimeoutError:
                stop_owned_processes(force=True)
                try:
                    return await asyncio.wait_for(
                        asyncio.shield(communication), timeout=_TERMINATION_GRACE_SECONDS
                    )
                except TimeoutError as exc:
                    communication.cancel()
                    await asyncio.gather(communication, return_exceptions=True)
                    raise UnsafeOperation("command cleanup did not complete") from exc
            # A descendant can close its pipes and still ignore TERM.
            if os.name == "posix":
                stop_owned_processes(force=True)
            return output

        async def bounded_cleanup() -> tuple[bytes, bytes]:
            cleanup = asyncio.create_task(stop_and_collect())
            try:
                return await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                await asyncio.shield(cleanup)
                raise

        timed_out = False
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                asyncio.shield(communication), timeout=effective_timeout
            )
        except TimeoutError:
            timed_out = True
            stdout_bytes, stderr_bytes = await bounded_cleanup()
        except asyncio.CancelledError:
            await bounded_cleanup()
            raise
        if process.returncode is None:
            raise UnsafeOperation("command exit status unavailable")
        return CommandResult(
            args=tuple(args),
            cwd=str(resolved_cwd),
            exit_code=124 if timed_out else process.returncode,
            stdout=stdout_bytes.decode("utf-8", errors="replace"),
            stderr=stderr_bytes.decode("utf-8", errors="replace"),
            timed_out=timed_out,
        )


class GitCheckpointManager:
    def __init__(self, runner: SafeCommandRunner) -> None:
        self.runner = runner

    async def checkpoint(self, worktree: str, artifact_dir: str) -> dict[str, str]:
        artifact_root = ensure_allowed_path(artifact_dir, self.runner.allowed_roots)

        async def checked(args: list[str]) -> CommandResult:
            result = await self.runner.run(args, cwd=worktree)
            if result.exit_code != 0 or result.timed_out:
                raise UnsafeOperation(f"checkpoint command failed: {' '.join(args)}")
            return result

        head = await checked(["git", "rev-parse", "HEAD"])
        revision = head.stdout.strip()
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
            raise UnsafeOperation("invalid checkpoint HEAD")
        status = await checked(["git", "status", "--porcelain=v1"])
        diff = await checked(["git", "diff", "--binary"])
        staged = await checked(["git", "diff", "--cached", "--binary"])
        final_head = await checked(["git", "rev-parse", "HEAD"])
        if final_head.stdout.strip() != revision:
            raise UnsafeOperation("checkpoint HEAD changed during capture")

        # No output is changed before all Git reads succeed. Replace individual
        # files rather than following pre-existing links; store exact hash bytes.
        artifact_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name, result in (
            ("HEAD.txt", head),
            ("status.txt", status),
            ("working.patch", diff),
            ("staged.patch", staged),
        ):
            fd, temp_name = tempfile.mkstemp(prefix=f".{name}.", dir=artifact_root)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(result.stdout.encode("utf-8"))
                    stream.flush()
                    os.fsync(stream.fileno())
                Path(temp_name).replace(artifact_root / name)
            finally:
                Path(temp_name).unlink(missing_ok=True)
        return {
            "head": revision,
            "status_sha256": sha256_bytes(status.stdout.encode()),
            "diff_sha256": sha256_bytes(diff.stdout.encode()),
            "staged_sha256": sha256_bytes(staged.stdout.encode()),
            "artifact_dir": str(artifact_root),
        }
