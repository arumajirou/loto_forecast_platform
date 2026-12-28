"""Deterministic exclusive-GPU state machine.

The supervisor intentionally contains no LLM routing logic. It drains an optional
external request gate, unloads the configured LLM runtime, verifies that the GPU is
actually free, executes exactly one forecast command, then restores the LLM.
"""

from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .adapters import ExternalGate, GpuSnapshot, HttpRuntime, NvidiaSmiProbe
from .models import SupervisorConfig, SupervisorState


class ExclusiveGpuError(RuntimeError):
    """Base exception for exclusive GPU handoff failures."""


class QwenReloadedDuringForecast(ExclusiveGpuError):
    """Raised when a bypassing client causes the unloaded LLM to return."""


class ExclusiveGpuSupervisor:
    def __init__(
        self,
        config: SupervisorConfig,
        *,
        shared_gpu_lease: bool = False,
        allow_interrupt: bool = False,
    ) -> None:
        self.config = config
        # Experimental opt-in for a cooperating direct child only. Existing
        # CLI/MCP/Adaptive callers retain the legacy execution path.
        self._shared_gpu_lease = shared_gpu_lease
        self._allow_interrupt = allow_interrupt
        self._shared_lease_fd: int | None = None
        self._shared_state_root: Path | None = None
        self._shared_cleanup_complete = True
        self._shared_safe_to_release = False
        self._shared_gpu_uuid: str | None = None
        self._shared_gate_failed = False
        self._shared_identity_failed = False
        self._shared_runtime_failed = False
        self._sigterm_requested = False
        self.runtime = HttpRuntime(config.qwen)
        self.gpu = NvidiaSmiProbe(config.gpu)
        self.gate = ExternalGate(config.gate) if config.gate is not None else None
        self.state = SupervisorState.IDLE
        self.events: list[dict[str, Any]] = []
        self.config.output_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()

    def _record(self, event: str, **payload: Any) -> None:
        row = {"at_utc": self._now(), "state": self.state, "event": event, **payload}
        self.events.append(row)
        with (self.config.output_dir / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    def _transition(self, state: SupervisorState) -> None:
        previous = self.state
        self.state = state
        self._record("transition", previous=previous, current=state)
        self._write_state()

    def _write_state(self) -> None:
        payload = {"state": self.state, "updated_at_utc": self._now()}
        target = self.config.output_dir / "state.json"
        temp = target.with_suffix(".json.tmp")
        temp.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
        temp.replace(target)

    def _acquire_lock(self) -> int:
        self.config.lock_path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        try:
            fd = os.open(self.config.lock_path, flags, 0o600)
        except FileExistsError as exc:
            raise ExclusiveGpuError(
                f"GPU exclusive lock already exists: {self.config.lock_path}"
            ) from exc
        try:
            data = f"pid={os.getpid()}\nstarted_at_utc={self._now()}\n".encode()
            if os.write(fd, data) != len(data):
                raise OSError("incomplete GPU exclusive lock write")
        except BaseException:
            self._release_lock(fd)
            raise
        return fd

    def _release_lock(self, fd: int) -> None:
        # Keep the inode pinned until unlink; never remove a known replacement.
        # This is a cooperating-writer contract, not a hostile directory sandbox.
        try:
            owned = os.fstat(fd)
            try:
                current = self.config.lock_path.lstat()
            except FileNotFoundError:
                return
            if (owned.st_dev, owned.st_ino) != (current.st_dev, current.st_ino):
                raise ExclusiveGpuError("GPU exclusive lock identity changed")
            self.config.lock_path.unlink()
        finally:
            os.close(fd)

    @staticmethod
    def _terminate_process(proc: subprocess.Popen[str], grace_seconds: float) -> None:
        if proc.poll() is not None:
            return
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
        try:
            proc.wait(timeout=grace_seconds)
            return
        except subprocess.TimeoutExpired:
            pass
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
        proc.wait(timeout=grace_seconds)

    @staticmethod
    def _shared_exit_status(proc: subprocess.Popen[str]) -> int | None:
        # Keep the session leader unreaped until group cleanup is complete.
        # Its unreaped PID prevents reuse of the numeric group identity.
        info = os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if info is None or info.si_pid == 0:
            return None
        if info.si_code == os.CLD_EXITED:
            return info.si_status
        return -info.si_status

    @staticmethod
    def _shared_session_members(leader: int) -> dict[int, int]:
        """Live members of the original session, excluding its pinned leader."""
        members: dict[int, int] = {}
        for entry in Path("/proc").iterdir():
            if not entry.name.isdecimal() or int(entry.name) == leader:
                continue
            try:
                raw = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            except (FileNotFoundError, ProcessLookupError):
                continue
            fields = raw.rsplit(")", 1)[1].split()
            state, group, session = fields[0], int(fields[2]), int(fields[3])
            if session == leader and state not in {"Z", "X", "x"}:
                members[int(entry.name)] = group
        return members

    def _signal_shared_group(self, proc: subprocess.Popen[str], sig: int) -> None:
        self._shared_exit_status(proc)
        if os.getpgid(proc.pid) != proc.pid or os.getsid(proc.pid) != proc.pid:
            raise ExclusiveGpuError("forecast group identity is unverified")
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass

    def _finish_shared_forecast(self, proc: subprocess.Popen[str]) -> None:
        """Bounded cleanup of the original group while its leader is waitable.

        This does not certify descendants that created a separate session.
        Unverified cleanup or a child left behind after normal leader exit
        retains the persistent handoff marker for operator reconciliation.
        """
        grace = self.config.forecast.terminate_grace_seconds
        try:
            status = self._shared_exit_status(proc)
            members = self._shared_session_members(proc.pid)
            residual_after_exit = status is not None and bool(members)
            for sig in (signal.SIGTERM, signal.SIGKILL):
                if status is not None and not members:
                    break
                if status is None or proc.pid in members.values():
                    self._signal_shared_group(proc, sig)
                deadline = time.monotonic() + grace
                while time.monotonic() < deadline:
                    status = self._shared_exit_status(proc)
                    members = self._shared_session_members(proc.pid)
                    if status is not None and not members:
                        break
                    time.sleep(max(0.0, min(0.02, deadline - time.monotonic())))
            status = self._shared_exit_status(proc)
            members = self._shared_session_members(proc.pid)
            if status is None or members:
                raise ExclusiveGpuError("shared forecast session cleanup is unverified")
        except BaseException:
            # Inspection failure must not leave the known leader running.
            # Preserve the marker; only signal the still-pinned original group.
            self._signal_shared_group(proc, signal.SIGKILL)
            raise
        finally:
            # This is the only reaping point. Do not signal the group afterwards.
            proc.wait(timeout=grace)
        if residual_after_exit:
            raise ExclusiveGpuError("forecast leader exited leaving live session members")
        self._shared_cleanup_complete = True

    def _shared_lease_validate_preconditions(self) -> None:
        if self._shared_lease_fd is not None:
            raise ExclusiveGpuError("shared supervisor scope is already active")
        if self.config.residency.mode != "handoff":
            raise ExclusiveGpuError("shared GPU handoff does not support adaptive residency yet")
        if not sys.platform.startswith("linux") or self.config.gpu.index != 0:
            raise ExclusiveGpuError("shared GPU handoff requires the single-GPU Linux contract")
        if (
            self.gate is None
            or self.config.gate is None
            or not self.config.monitor_qwen_during_forecast
        ):
            raise ExclusiveGpuError("shared GPU handoff requires a monitored request gate")
        if not self.config.restore_qwen_if_initially_running:
            raise ExclusiveGpuError("shared GPU handoff requires LLM restoration")

    def _shared_lease_validate_timeouts(self) -> None:
        timeout = self.config.forecast.timeout_seconds
        if timeout is None or not math.isfinite(timeout) or timeout <= 0:
            raise ExclusiveGpuError("shared GPU handoff requires a bounded forecast timeout")
        for duration in (
            self.config.forecast.terminate_grace_seconds,
            self.config.qwen.poll_interval_seconds,
        ):
            if not math.isfinite(duration) or duration <= 0:
                raise ExclusiveGpuError("shared GPU handoff requires bounded cleanup and polling")

    def _shared_lease_validate_delegation(self) -> None:
        reserved = {"LOTO_GPU_DELEGATED_FD", "LOTO_GPU_DELEGATED_PARENT_PID"}
        if reserved.intersection(os.environ) or reserved.intersection(self.config.forecast.env):
            raise ExclusiveGpuError("nested or externally supplied GPU delegation is forbidden")

    def _shared_lease_state_root(self) -> Path:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        if not state.is_absolute():
            raise ExclusiveGpuError("shared GPU state root must be absolute")
        state = state.resolve()
        child_state = Path(self.config.forecast.env.get("XDG_STATE_HOME", str(state)))
        if not child_state.is_absolute() or child_state.resolve() != state:
            raise ExclusiveGpuError("forecast cannot override the shared GPU state root")
        return state

    def _shared_lease_reset_state(self, fd: int, state: Path) -> None:
        self._shared_lease_fd = fd
        self._shared_state_root = state
        self._shared_cleanup_complete = True
        self._shared_safe_to_release = False
        self._shared_gpu_uuid = None
        self._shared_gate_failed = False
        self._shared_identity_failed = False
        self._shared_runtime_failed = False

    @contextmanager
    def _shared_lease_scope(self) -> Iterator[None]:
        if not self._shared_gpu_lease:
            yield
            return
        self._shared_lease_validate_preconditions()
        self._shared_lease_validate_timeouts()
        self._shared_lease_validate_delegation()
        state = self._shared_lease_state_root()
        from loto.harness.resources.delegation import supervised_gpu_lease

        with supervised_gpu_lease(
            state / "loto-harness" / "leases",
            timeout_seconds=self.config.gpu.free_timeout_seconds,
        ) as (fd, confirm_safe):
            self._shared_lease_reset_state(fd, state)
            try:
                yield
            finally:
                self._shared_lease_fd = None
                self._shared_state_root = None
            if self._shared_safe_to_release:
                confirm_safe()

    def _runtime_running(self) -> bool:
        if not self._shared_gpu_lease:
            return self.runtime.running()
        identity = self.runtime.identity_snapshot()
        if not identity.body_sha256:
            raise ExclusiveGpuError("LLM runtime observation is unavailable")
        return identity.running

    def _verify_shared_gate(self, expected: str) -> None:
        if not self._shared_gpu_lease:
            return
        if self.gate is None or self.config.gate is None:
            raise ExclusiveGpuError("shared GPU handoff requires a configured request gate")
        status = self.gate.status()
        if status.get("state") != expected:
            raise ExclusiveGpuError(f"request gate readback did not confirm {expected}")
        if expected == "CLOSED":
            in_flight = status.get(self.config.gate.in_flight_field)
            if type(in_flight) is not int or in_flight != 0:
                raise ExclusiveGpuError("closed request gate has unverified in-flight requests")

    def _monitor_shared_gate(self) -> None:
        if self._shared_gpu_lease:
            try:
                self._verify_shared_gate("CLOSED")
            except BaseException:
                # A later successful readback cannot establish uninterrupted closure.
                self._shared_gate_failed = True
                raise

    def _wait_gpu_free(self) -> GpuSnapshot:
        snapshot = self.gpu.wait_free()
        if self._shared_gpu_lease:
            if not snapshot.uuid or (
                self._shared_gpu_uuid is not None and snapshot.uuid != self._shared_gpu_uuid
            ):
                self._shared_identity_failed = True
                raise ExclusiveGpuError("GPU identity changed during shared handoff")
            if self.gpu.processes(gpu_uuid=snapshot.uuid):
                raise ExclusiveGpuError("GPU compute processes remain")
            self._shared_gpu_uuid = snapshot.uuid
        return snapshot

    def _forecast_environment(self) -> tuple[dict[str, str], dict[str, Any]]:
        env = os.environ.copy()
        env.update(self.config.forecast.env)
        env["CUDA_VISIBLE_DEVICES"] = str(self.config.gpu.index)
        popen_kwargs: dict[str, Any] = {}
        if self._shared_gpu_lease:
            if self._shared_lease_fd is None or self._shared_state_root is None:
                raise ExclusiveGpuError("shared GPU lease scope is missing")
            env["XDG_STATE_HOME"] = str(self._shared_state_root)
            env["LOTO_GPU_DELEGATED_FD"] = str(self._shared_lease_fd)
            env["LOTO_GPU_DELEGATED_PARENT_PID"] = str(os.getpid())
            popen_kwargs["pass_fds"] = (self._shared_lease_fd,)
            self._monitor_shared_gate()
        return env, popen_kwargs

    def _forecast_exit_code(self, proc: subprocess.Popen[str]) -> int | None:
        if self._shared_gpu_lease:
            return self._shared_exit_status(proc)
        return proc.poll()

    def _raise_if_qwen_reappeared(self, proc: subprocess.Popen[str]) -> None:
        if not self.config.monitor_qwen_during_forecast or not self._runtime_running():
            return
        if self._shared_gpu_lease:
            self._shared_runtime_failed = True
        self._record("qwen_reappeared_during_forecast", forecast_pid=proc.pid)
        if not self._shared_gpu_lease:
            self._terminate_process(proc, self.config.forecast.terminate_grace_seconds)
        raise QwenReloadedDuringForecast(
            "Qwen became reachable while forecast owned the GPU; "
            "a gate bypass or background client likely reloaded it"
        )

    def _raise_if_forecast_timeout(self, proc: subprocess.Popen[str], started: float) -> None:
        timeout = self.config.forecast.timeout_seconds
        if timeout is not None and time.monotonic() - started > timeout:
            self._record("forecast_timeout", timeout_seconds=timeout)
            if not self._shared_gpu_lease:
                self._terminate_process(proc, self.config.forecast.terminate_grace_seconds)
            raise ExclusiveGpuError(f"forecast command exceeded timeout={timeout}s")

    def _handle_sigterm(self, signum: int, frame: Any) -> None:
        self._sigterm_requested = True

    def _raise_if_sigterm(self, proc: subprocess.Popen[str]) -> None:
        if not self._sigterm_requested:
            return
        self._record("sigterm_received")
        if not self._shared_gpu_lease:
            self._terminate_process(proc, self.config.forecast.terminate_grace_seconds)
        raise ExclusiveGpuError("forecast terminated after SIGTERM")

    def _run_forecast(self) -> int:
        env, popen_kwargs = self._forecast_environment()
        stdout_path = self.config.output_dir / "forecast.stdout.log"
        stderr_path = self.config.output_dir / "forecast.stderr.log"
        with (
            stdout_path.open("w", encoding="utf-8") as stdout,
            stderr_path.open("w", encoding="utf-8") as stderr,
        ):
            proc = subprocess.Popen(
                self.config.forecast.command,
                cwd=self.config.forecast.cwd,
                env=env,
                stdout=stdout,
                stderr=stderr,
                text=True,
                start_new_session=os.name == "posix",
                **popen_kwargs,
            )
            if self._shared_gpu_lease:
                self._shared_cleanup_complete = False
            try:
                started = time.monotonic()
                self._record("forecast_started", pid=proc.pid, command=self.config.forecast.command)
                while True:
                    self._monitor_shared_gate()
                    self._raise_if_sigterm(proc)
                    return_code = self._forecast_exit_code(proc)
                    if return_code is not None:
                        self._record("forecast_exited", return_code=return_code)
                        return return_code
                    self._raise_if_qwen_reappeared(proc)
                    self._raise_if_forecast_timeout(proc, started)
                    time.sleep(min(self.config.qwen.poll_interval_seconds, 1.0))
            finally:
                if self._shared_gpu_lease:
                    self._finish_shared_forecast(proc)

    def run(self) -> dict[str, Any]:
        self._sigterm_requested = False
        previous_handler = signal.signal(signal.SIGTERM, self._handle_sigterm)
        try:
            with self._shared_lease_scope():
                return self._run_handoff()
        finally:
            signal.signal(signal.SIGTERM, previous_handler)

    def _run_handoff(self) -> dict[str, Any]:
        lock_fd = self._acquire_lock()
        release_allowed = False

        def confirm_release() -> None:
            nonlocal release_allowed
            release_allowed = True

        try:
            result = self._run_handoff_locked(confirm_release)
            confirm_release()
            return result
        finally:
            if release_allowed:
                self._release_lock(lock_fd)
            else:
                # An exceptional, unverified outcome keeps the legacy guard.
                os.close(lock_fd)

    def _run_handoff_locked(self, confirm_release: Callable[[], None]) -> dict[str, Any]:
        qwen_initially_running = False
        qwen_stopped = False
        qwen_stop_attempted = False
        qwen_restored = False
        gate_closed = False
        gate_close_attempted = False
        forecast_attempted = False
        gpu_free_attempted = False
        preflight_known = False
        gate_reopened = False
        forecast_exit_code: int | None = None
        failure: str | None = None
        try:
            self._write_state()
            qwen_initially_running = self._runtime_running()
            preflight_known = True
            self._record("preflight", qwen_initially_running=qwen_initially_running)
            if self.config.require_qwen_initially_running and not qwen_initially_running:
                raise ExclusiveGpuError("selected Qwen runtime must be live before the GPU handoff")

            if self.gate is not None:
                self._transition(SupervisorState.DRAINING)
                gate_close_attempted = True
                self.gate.drain_and_close()
                self._verify_shared_gate("CLOSED")
                gate_closed = True
                self._record("gate_closed")

            if qwen_initially_running:
                busy_state: object = False
                probe = getattr(self.runtime, "busy", None)
                if callable(probe):
                    try:
                        busy_state = probe()
                    except Exception:
                        busy_state = None
                if busy_state is not False and not self._allow_interrupt:
                    raise ExclusiveGpuError("BLOCKED_LLM_BUSY: runtime busy or state unknown")
                self._transition(SupervisorState.QWEN_STOPPING)
                qwen_stop_attempted = True
                self.runtime.stop()
                self.runtime.wait_running(False)
                if self._shared_gpu_lease and self._runtime_running():
                    raise ExclusiveGpuError("LLM stop was not confirmed")
                qwen_stopped = True
                self._record("qwen_stopped")

            self._transition(SupervisorState.GPU_FREE)
            gpu_free_attempted = True
            before = self._wait_gpu_free()
            self._record("gpu_free_before_forecast", snapshot=before.__dict__)

            self._transition(SupervisorState.FORECAST_RUNNING)
            forecast_attempted = True
            forecast_exit_code = self._run_forecast()
            if forecast_exit_code != 0:
                raise ExclusiveGpuError(
                    f"forecast command failed with exit code {forecast_exit_code}"
                )

            self._transition(SupervisorState.FORECAST_STOPPING)
            after = self._wait_gpu_free()
            self._record("gpu_free_after_forecast", snapshot=after.__dict__)
        except Exception as exc:
            failure = f"{type(exc).__name__}: {exc}"
            self._transition(SupervisorState.FAILED)
            self._record("failure", error=failure)
        finally:
            restore_required = (
                self.config.restore_qwen_if_initially_running
                and qwen_initially_running
                and qwen_stopped
            )
            restore_safe = True
            if self._shared_gpu_lease:
                try:
                    if not preflight_known:
                        raise ExclusiveGpuError("LLM preflight outcome is unverified")
                    if gate_close_attempted and not gate_closed:
                        raise ExclusiveGpuError("gate close outcome is unverified")
                    if gate_closed:
                        self._verify_shared_gate("CLOSED")
                    if self._shared_identity_failed:
                        raise ExclusiveGpuError("GPU identity continuity is unverified")
                    if self._shared_gate_failed:
                        raise ExclusiveGpuError("request gate continuity is unverified")
                    if self._shared_runtime_failed:
                        raise ExclusiveGpuError("LLM reappeared during GPU ownership")
                    if not self._shared_cleanup_complete:
                        raise ExclusiveGpuError("forecast cleanup is unverified")
                    if qwen_stop_attempted and not qwen_stopped:
                        raise ExclusiveGpuError("LLM stop outcome is unverified")
                    if qwen_stopped or forecast_attempted or gpu_free_attempted:
                        if self._runtime_running():
                            raise ExclusiveGpuError("LLM unexpectedly running before restoration")
                        self._wait_gpu_free()
                except Exception as exc:
                    restore_safe = False
                    safety_error = f"{type(exc).__name__}: {exc}"
                    failure = f"{failure}; safety={safety_error}" if failure else safety_error
                    self.state = SupervisorState.FAILED
                    self._write_state()
                    self._record("shared_restore_blocked", error=safety_error)
            if restore_required and restore_safe:
                try:
                    self._transition(SupervisorState.QWEN_RESTORING)
                    if self._shared_gpu_lease:
                        self._monitor_shared_gate()
                    self.runtime.start()
                    self.runtime.wait_running(True)
                    if self._shared_gpu_lease and not self._runtime_running():
                        raise ExclusiveGpuError("LLM restoration was not confirmed")
                    if self._shared_gpu_lease:
                        self._monitor_shared_gate()
                    qwen_restored = True
                    self._transition(SupervisorState.QWEN_READY)
                    self._record("qwen_restored")
                except Exception as exc:
                    restore_error = f"{type(exc).__name__}: {exc}"
                    restore_failure = f"LLM_RESTORE_FAILED; restore={restore_error}"
                    failure = f"{failure}; {restore_failure}" if failure else restore_failure
                    self.state = SupervisorState.FAILED
                    self._write_state()
                    self._record("qwen_restore_failed", error=restore_error)

            if (
                self.gate is not None
                and gate_closed
                and restore_safe
                and (not restore_required or qwen_restored)
            ):
                try:
                    if self._shared_gpu_lease:
                        self._monitor_shared_gate()
                        if self._runtime_running() != qwen_initially_running:
                            raise ExclusiveGpuError("runtime state changed before gate reopen")
                    self.gate.open()
                    self._verify_shared_gate("OPEN")
                    gate_reopened = True
                    self._record("gate_reopened")
                except Exception as exc:
                    gate_error = f"{type(exc).__name__}: {exc}"
                    failure = f"{failure}; gate_open={gate_error}" if failure else gate_error
                    self.state = SupervisorState.FAILED
                    self._write_state()
                    self._record("gate_reopen_failed", error=gate_error)

            self._shared_safe_to_release = (
                restore_safe
                and (not restore_required or qwen_restored)
                and (not gate_close_attempted or gate_reopened)
            )
            success = (
                failure is None
                and forecast_exit_code == 0
                and (not self._shared_gpu_lease or self._shared_safe_to_release)
            )
            if success:
                self.state = SupervisorState.IDLE
                self._write_state()
            result = {
                "status": "PASS" if success else "FAILED",
                "exit_code": 0 if success else 2,
                "state": self.state,
                "qwen_initially_running": qwen_initially_running,
                "qwen_stopped": qwen_stopped,
                "qwen_restored": qwen_restored,
                "gate_reopened": gate_reopened,
                "forecast_exit_code": forecast_exit_code,
                "failure": failure,
                "output_dir": str(self.config.output_dir),
                "finished_at_utc": self._now(),
            }
            if self._shared_gpu_lease:
                result["shared_handoff_verified"] = self._shared_safe_to_release
            # A result-write failure after verified success must not leak the lock.
            # Before that point an exceptional exit retains the guard.
            if success and (not self._shared_gpu_lease or self._shared_safe_to_release):
                confirm_release()
            (self.config.output_dir / "result.json").write_text(
                json.dumps(result, indent=2, ensure_ascii=False, default=str) + "\n",
                encoding="utf-8",
            )
        return result
