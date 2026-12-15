from __future__ import annotations

import asyncio
import math
import os
import re
import shutil
import signal
import tempfile
from collections.abc import Iterable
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
    stdout_truncated: bool = False
    stderr_truncated: bool = False

    @property
    def signature(self) -> str:
        payload = f"{self.exit_code}\n{self.stderr[-4000:]}\n{self.stdout[-4000:]}".encode()
        return sha256_bytes(payload)


class SafeCommandRunner:
    def __init__(
        self,
        allowed_roots: list[str],
        default_timeout: int = 300,
        *,
        output_limit: int = 4 * 1024 * 1024,
        allowed_commands: Iterable[tuple[str, ...]] | None = None,
        trusted_path: str | None = None,
    ) -> None:
        if output_limit <= 0:
            raise UnsafeOperation("output limit must be positive")
        self.allowed_roots = allowed_roots
        self.default_timeout = default_timeout
        self.output_limit = output_limit
        self._trusted_path = trusted_path if trusted_path is not None else os.defpath
        if any(not Path(part).is_absolute() for part in self._trusted_path.split(os.pathsep)):
            raise UnsafeOperation("trusted PATH must contain only absolute directories")
        commands = allowed_commands if allowed_commands is not None else (
            ("git", "rev-parse", "HEAD"),
            ("git", "status", "--porcelain=v1"),
            ("git", "diff", "--binary"),
            ("git", "diff", "--cached", "--binary"),
        )
        self._commands: dict[tuple[str, ...], tuple[Path, str]] = {}
        for command in commands:
            if not command or not command[0]:
                raise UnsafeOperation("empty allowed command")
            name = command[0]
            if Path(name).is_absolute():
                executable = name
            elif Path(name).name == name and os.name == "posix":
                executable = shutil.which(name, path=self._trusted_path)
            elif Path(name).name == name:
                # Windows lookup may search cwd; explicitly inspect trusted directories.
                executable = next(
                    (str(candidate) for directory in self._trusted_path.split(os.pathsep)
                     if (candidate := Path(directory) / (name if name.lower().endswith(".exe")
                                                        else name + ".exe")).is_file()),
                    None,
                )
            else:
                executable = None
            if executable is None:
                raise UnsafeOperation("allowed executable not found")
            try:
                resolved = Path(executable).resolve(strict=True)
                digest = sha256_bytes(resolved.read_bytes())
            except OSError as exc:
                raise UnsafeOperation("allowed executable unavailable") from exc
            if os.name == "nt" and resolved.suffix.lower() != ".exe":
                raise UnsafeOperation("only native Windows executables are allowed")
            self._commands[command] = (resolved, digest)

    def _authorized_executable(self, args: list[str]) -> str:
        entry = self._commands.get(tuple(args))
        if entry is None:
            raise UnsafeOperation("command outside exact argv allowlist")
        path, expected = entry
        try:
            if path.resolve(strict=True) != path:
                raise UnsafeOperation("allowed executable path changed")
            actual = sha256_bytes(path.read_bytes())
        except OSError as exc:
            raise UnsafeOperation("allowed executable unavailable") from exc
        if actual != expected:
            raise UnsafeOperation("allowed executable identity changed")
        return str(path)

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
        if not math.isfinite(effective_timeout) or effective_timeout <= 0:
            raise UnsafeOperation("command timeout must be positive")
        resolved_cwd = ensure_allowed_path(cwd, self.allowed_roots)
        executable = self._authorized_executable(args)
        allowed_env = {
            "LANG", "LC_ALL", "LC_CTYPE", "SYSTEMROOT", "WINDIR",
            "TEMP", "TMP", "TMPDIR", "TZ",
        }
        process_env = {key: value for key, value in os.environ.items()
                       if key.upper() in allowed_env}
        if env:
            if any(key.upper() not in allowed_env - {"PATH", "SYSTEMROOT", "WINDIR"}
                   for key in env):
                raise UnsafeOperation("environment variable outside allowlist")
            process_env.update(env)
        process_env["PATH"] = self._trusted_path
        process_env["GIT_CONFIG_NOSYSTEM"] = "1"
        process_env["GIT_CONFIG_GLOBAL"] = os.devnull
        process_env["GIT_TERMINAL_PROMPT"] = "0"
        spawn = asyncio.create_task(asyncio.create_subprocess_exec(
            executable, *args[1:],
            cwd=resolved_cwd,
            env=process_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=os.name == "posix",
        ))
        spawn_cancelled = False
        while not spawn.done():
            try:
                await asyncio.shield(spawn)
            except asyncio.CancelledError:
                spawn_cancelled = True
        process = spawn.result()

        async def drain(stream: asyncio.StreamReader) -> tuple[bytes, bool]:
            captured = bytearray()
            truncated = False
            while chunk := await stream.read(65536):
                remaining = self.output_limit - len(captured)
                captured.extend(chunk[:remaining])
                truncated |= len(chunk) > remaining
            return bytes(captured), truncated

        async def collect() -> tuple[tuple[bytes, bool], tuple[bytes, bool]]:
            if process.stdout is None or process.stderr is None:
                raise UnsafeOperation("command output pipes unavailable")
            stdout, stderr = await asyncio.gather(
                drain(process.stdout), drain(process.stderr)
            )
            await process.wait()
            return stdout, stderr

        communication = asyncio.create_task(collect())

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

        async def stop_and_collect() -> tuple[tuple[bytes, bool], tuple[bytes, bool]]:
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

        async def bounded_cleanup() -> tuple[tuple[bytes, bool], tuple[bytes, bool]]:
            cleanup = asyncio.create_task(stop_and_collect())
            cancelled = False
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    # Repeated cancellation must not abandon the owned cleanup task.
                    cancelled = True
            result = cleanup.result()
            if cancelled:
                raise asyncio.CancelledError
            return result

        timed_out = False
        try:
            if spawn_cancelled:
                raise asyncio.CancelledError
            (stdout_bytes, stdout_truncated), (stderr_bytes, stderr_truncated) = await asyncio.wait_for(
                asyncio.shield(communication), timeout=effective_timeout
            )
        except TimeoutError:
            timed_out = True
            (stdout_bytes, stdout_truncated), (stderr_bytes, stderr_truncated) = await bounded_cleanup()
        except asyncio.CancelledError:
            await bounded_cleanup()
            raise
        if process.returncode is None:
            raise UnsafeOperation("command exit status unavailable")
        # A normally exiting parent may leave descendants that closed both pipes.
        if os.name == "posix" and not timed_out:
            stop_owned_processes(force=True)
        return CommandResult(
            args=tuple(args),
            cwd=str(resolved_cwd),
            exit_code=124 if timed_out else process.returncode,
            stdout=stdout_bytes.decode("utf-8", errors="replace"),
            stderr=stderr_bytes.decode("utf-8", errors="replace"),
            timed_out=timed_out,
            stdout_truncated=stdout_truncated,
            stderr_truncated=stderr_truncated,
        )


class GitCheckpointManager:
    def __init__(self, runner: SafeCommandRunner) -> None:
        self.runner = runner

    async def checkpoint(self, worktree: str, artifact_dir: str) -> dict[str, str]:
        artifact_root = ensure_allowed_path(artifact_dir, self.runner.allowed_roots)

        async def checked(args: list[str]) -> CommandResult:
            result = await self.runner.run(args, cwd=worktree)
            if (result.exit_code != 0 or result.timed_out
                    or result.stdout_truncated or result.stderr_truncated):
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
