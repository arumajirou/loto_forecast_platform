from __future__ import annotations

import asyncio
import json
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
    @staticmethod
    def _validate_output_limit(output_limit: int) -> None:
        if output_limit <= 0:
            raise UnsafeOperation("output limit must be positive")

    @staticmethod
    def _resolve_trusted_path(trusted_path: str | None) -> str:
        resolved = trusted_path if trusted_path is not None else os.defpath
        if any(not Path(part).is_absolute() for part in resolved.split(os.pathsep)):
            raise UnsafeOperation("trusted PATH must contain only absolute directories")
        return resolved

    @staticmethod
    def _default_allowed_commands() -> tuple[tuple[str, ...], ...]:
        return (
            ("git", "rev-parse", "HEAD"),
            ("git", "status", "--porcelain=v1"),
            ("git", "diff", "--binary"),
            ("git", "diff", "--cached", "--binary"),
        )

    @staticmethod
    def _resolve_executable(name: str, trusted_path: str) -> str | None:
        if Path(name).is_absolute():
            return name
        if Path(name).name == name and os.name == "posix":
            return shutil.which(name, path=trusted_path)
        if Path(name).name == name:
            # Windows lookup may search cwd; explicitly inspect trusted directories.
            return next(
                (
                    str(candidate)
                    for directory in trusted_path.split(os.pathsep)
                    if (
                        candidate := Path(directory)
                        / (name if name.lower().endswith(".exe") else name + ".exe")
                    ).is_file()
                ),
                None,
            )
        return None

    @staticmethod
    def _load_executable(executable: str) -> tuple[Path, str]:
        try:
            resolved = Path(executable).resolve(strict=True)
            digest = sha256_bytes(resolved.read_bytes())
        except OSError as exc:
            raise UnsafeOperation("allowed executable unavailable") from exc
        if os.name == "nt" and resolved.suffix.lower() != ".exe":
            raise UnsafeOperation("only native Windows executables are allowed")
        return (resolved, digest)

    @staticmethod
    def _register_command(command: tuple[str, ...], trusted_path: str) -> tuple[Path, str]:
        if not command or not command[0]:
            raise UnsafeOperation("empty allowed command")
        executable = SafeCommandRunner._resolve_executable(command[0], trusted_path)
        if executable is None:
            raise UnsafeOperation("allowed executable not found")
        return SafeCommandRunner._load_executable(executable)

    def __init__(
        self,
        allowed_roots: list[str],
        default_timeout: int = 300,
        *,
        output_limit: int = 4 * 1024 * 1024,
        allowed_commands: Iterable[tuple[str, ...]] | None = None,
        trusted_path: str | None = None,
    ) -> None:
        self._validate_output_limit(output_limit)
        self.allowed_roots = allowed_roots
        self.default_timeout = default_timeout
        self.output_limit = output_limit
        self._trusted_path = self._resolve_trusted_path(trusted_path)
        commands = (
            allowed_commands if allowed_commands is not None else self._default_allowed_commands()
        )
        self._commands: dict[tuple[str, ...], tuple[Path, str]] = {}
        for command in commands:
            self._commands[command] = self._register_command(command, self._trusted_path)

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
            "LANG",
            "LC_ALL",
            "LC_CTYPE",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "TMPDIR",
            "TZ",
        }
        process_env = {
            key: value for key, value in os.environ.items() if key.upper() in allowed_env
        }
        if env:
            if any(
                key.upper() not in allowed_env - {"PATH", "SYSTEMROOT", "WINDIR"} for key in env
            ):
                raise UnsafeOperation("environment variable outside allowlist")
            process_env.update(env)
        process_env["PATH"] = self._trusted_path
        process_env["GIT_CONFIG_NOSYSTEM"] = "1"
        process_env["GIT_CONFIG_GLOBAL"] = os.devnull
        process_env["GIT_TERMINAL_PROMPT"] = "0"
        deadline = asyncio.get_running_loop().time() + effective_timeout
        spawn = asyncio.create_task(
            asyncio.create_subprocess_exec(
                executable,
                *args[1:],
                cwd=resolved_cwd,
                env=process_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=os.name == "posix",
            )
        )
        spawn_cancelled = False
        spawn_timed_out = False
        try:
            await asyncio.wait_for(asyncio.shield(spawn), timeout=effective_timeout)
        except TimeoutError:
            spawn_timed_out = True
        except asyncio.CancelledError:
            spawn_cancelled = True

        # Do not abandon an in-flight spawn: it may already own a child.
        # The cleanup grace is separate from the command execution budget.
        if not spawn.done():
            cleanup_deadline = asyncio.get_running_loop().time() + _TERMINATION_GRACE_SECONDS
            while not spawn.done():
                remaining = cleanup_deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                try:
                    await asyncio.wait_for(asyncio.shield(spawn), timeout=remaining)
                except asyncio.CancelledError:
                    spawn_cancelled = True
                except TimeoutError:
                    break
            if not spawn.done():
                # asyncio's subprocess transport handles cancellation during
                # creation; a non-cooperative platform cannot be certified.
                spawn.cancel()
                raise UnsafeOperation("subprocess spawn cleanup deadline exceeded")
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
            stdout, stderr = await asyncio.gather(drain(process.stdout), drain(process.stderr))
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
            remaining = deadline - asyncio.get_running_loop().time()
            if spawn_timed_out or remaining <= 0:
                raise TimeoutError
            output = await asyncio.wait_for(asyncio.shield(communication), timeout=remaining)
            (stdout_bytes, stdout_truncated), (stderr_bytes, stderr_truncated) = output
        except TimeoutError:
            timed_out = True
            (
                (stdout_bytes, stdout_truncated),
                (stderr_bytes, stderr_truncated),
            ) = await bounded_cleanup()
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

    async def _checked_command(self, worktree: str, args: list[str]) -> CommandResult:
        result = await self.runner.run(args, cwd=worktree)
        if (
            result.exit_code != 0
            or result.timed_out
            or result.stdout_truncated
            or result.stderr_truncated
        ):
            raise UnsafeOperation(f"checkpoint command failed: {' '.join(args)}")
        return result

    async def _capture_git_state(
        self, worktree: str
    ) -> tuple[CommandResult, CommandResult, CommandResult, CommandResult, str]:
        head = await self._checked_command(worktree, ["git", "rev-parse", "HEAD"])
        revision = head.stdout.strip()
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
            raise UnsafeOperation("invalid checkpoint HEAD")
        status = await self._checked_command(worktree, ["git", "status", "--porcelain=v1"])
        diff = await self._checked_command(worktree, ["git", "diff", "--binary"])
        staged = await self._checked_command(worktree, ["git", "diff", "--cached", "--binary"])
        final_head = await self._checked_command(worktree, ["git", "rev-parse", "HEAD"])
        if final_head.stdout.strip() != revision:
            raise UnsafeOperation("checkpoint HEAD changed during capture")
        return head, status, diff, staged, revision

    @staticmethod
    def _write_synced(path: Path, data: bytes) -> None:
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    @staticmethod
    def _sync_directory(path: Path) -> None:
        if os.name == "posix":
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def _publish_generation(
        self,
        artifact_root: Path,
        files: dict[str, bytes],
        manifest: dict[str, object],
    ) -> dict[str, str]:
        # Publish a complete immutable generation, then atomically replace the
        # pointer. A failed generation never changes the active checkpoint.
        artifact_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        generation = Path(tempfile.mkdtemp(prefix="generation-", dir=artifact_root))
        pointer_temp: Path | None = None
        published = False
        try:
            for name, data in files.items():
                self._write_synced(generation / name, data)
            manifest_bytes = json.dumps(manifest, sort_keys=True).encode("utf-8")
            self._write_synced(generation / "manifest.json", manifest_bytes)
            self._sync_directory(generation)
            self._sync_directory(artifact_root)
            fd, temp_name = tempfile.mkstemp(prefix=".CURRENT.", dir=artifact_root)
            pointer_temp = Path(temp_name)
            with os.fdopen(fd, "wb") as stream:
                stream.write(
                    json.dumps(
                        {
                            "generation": generation.name,
                            "manifest_sha256": sha256_bytes(manifest_bytes),
                        },
                        sort_keys=True,
                    ).encode("utf-8")
                )
                stream.flush()
                os.fsync(stream.fileno())
            pointer_temp.replace(artifact_root / "CURRENT")
            published = True
            self._sync_directory(artifact_root)
        finally:
            if pointer_temp is not None:
                pointer_temp.unlink(missing_ok=True)
            if not published:
                shutil.rmtree(generation)
        return self.verify_checkpoint(str(artifact_root))

    async def checkpoint(self, worktree: str, artifact_dir: str) -> dict[str, str]:
        artifact_root = ensure_allowed_path(artifact_dir, self.runner.allowed_roots)
        head, status, diff, staged, revision = await self._capture_git_state(worktree)
        files = {
            "HEAD.txt": head.stdout.encode("utf-8"),
            "status.txt": status.stdout.encode("utf-8"),
            "working.patch": diff.stdout.encode("utf-8"),
            "staged.patch": staged.stdout.encode("utf-8"),
        }
        manifest = {
            "version": 1,
            "head": revision,
            "files": {name: sha256_bytes(data) for name, data in files.items()},
        }
        return self._publish_generation(artifact_root, files, manifest)

    @staticmethod
    def _read_regular(path: Path) -> bytes:
        if path.is_symlink() or not path.is_file():
            raise UnsafeOperation("checkpoint file is not regular")
        return path.read_bytes()

    @staticmethod
    def _generation_dir(root: Path, name: object) -> Path:
        if not isinstance(name, str) or not re.fullmatch(r"generation-[a-zA-Z0-9_]+", name):
            raise UnsafeOperation("invalid checkpoint generation")
        generation = root / name
        if generation.is_symlink() or not generation.is_dir():
            raise UnsafeOperation("invalid checkpoint generation directory")
        return generation

    @staticmethod
    def _check_manifest_digest(digest: str, pointer_digest: object, expected: str | None) -> None:
        if digest != pointer_digest:
            raise UnsafeOperation("checkpoint manifest hash mismatch")
        if expected is not None and digest != expected:
            raise UnsafeOperation("checkpoint differs from trusted manifest")

    def _read_checkpoint_files(
        self, generation: Path, names: set[str]
    ) -> tuple[dict[str, bytes], dict[str, str]]:
        contents = {name: self._read_regular(generation / name) for name in names}
        hashes = {name: sha256_bytes(data) for name, data in contents.items()}
        return contents, hashes

    def verify_checkpoint(
        self,
        artifact_dir: str,
        *,
        expected_head: str | None = None,
        expected_manifest_sha256: str | None = None,
    ) -> dict[str, str]:
        """Read only the committed generation and reject incomplete or changed evidence."""
        root = ensure_allowed_path(artifact_dir, self.runner.allowed_roots)
        names = {"HEAD.txt", "status.txt", "working.patch", "staged.patch"}
        try:
            pointer = json.loads(self._read_regular(root / "CURRENT"))
            generation = self._generation_dir(root, pointer["generation"])
            raw = self._read_regular(generation / "manifest.json")
            digest = sha256_bytes(raw)
            self._check_manifest_digest(
                digest, pointer["manifest_sha256"], expected_manifest_sha256
            )
            manifest = json.loads(raw)
            if manifest["version"] != 1 or set(manifest["files"]) != names:
                raise UnsafeOperation("invalid checkpoint manifest")
            contents, hashes = self._read_checkpoint_files(generation, names)
            if hashes != manifest["files"]:
                raise UnsafeOperation("checkpoint artifact hash mismatch")
            head = contents["HEAD.txt"].decode("utf-8").strip()
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) or head != manifest["head"]:
                raise UnsafeOperation("invalid checkpoint HEAD")
            if expected_head is not None and head != expected_head:
                raise UnsafeOperation("checkpoint HEAD mismatch")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise UnsafeOperation("invalid checkpoint evidence") from exc
        return {
            "head": head,
            "status_sha256": hashes["status.txt"],
            "diff_sha256": hashes["working.patch"],
            "staged_sha256": hashes["staged.patch"],
            "manifest_sha256": digest,
            "artifact_dir": str(generation),
            "checkpoint_root": str(root),
        }
