"""Shared GPU admission for existing acquire/release style schedulers."""

from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Generic, TypeVar

T = TypeVar("T")


class SharedGpuAdmission(Generic[T]):
    """Hold the common GPU lock from admission through local release.

    This is a cooperating, same-user, same-state-root contract, not an OS GPU
    sandbox. Explicit direct-child delegation is opt-in. Keep local scheduler
    policies and VRAM reservation accounting intact.
    """

    def __init__(
        self, *, delegated_fd: int | None = None, delegated_parent_pid: int | None = None
    ) -> None:
        if (delegated_fd is None) != (delegated_parent_pid is None):
            raise ValueError("delegation requires both the inherited FD and parent PID")
        if delegated_fd is not None and delegated_fd < 3:
            raise ValueError("invalid delegated FD")
        if delegated_parent_pid is not None and delegated_parent_pid <= 1:
            raise ValueError("invalid delegation parent PID")
        self._delegated_fd = delegated_fd
        self._delegated_parent_pid = delegated_parent_pid
        self._pid = os.getpid()
        self._guard = threading.Lock()
        self._active: dict[int, tuple[T, ExitStack]] = {}
        self._releasing: set[int] = set()
        self._gpu_condition = threading.Condition()
        self._gpu_waiters: deque[object] = deque()

    def _verify_owner(self) -> None:
        if os.getpid() != self._pid:
            raise RuntimeError("scheduler admission cannot be inherited across fork")

    @contextmanager
    def _gpu_turn(self, deadline: float) -> Iterator[None]:
        """Preserve arrival order within this scheduler, including timeout cleanup."""
        from loto.harness.resources.leases import ResourceLeaseTimeout

        ticket = object()
        with self._gpu_condition:
            self._gpu_waiters.append(ticket)
        try:
            with self._gpu_condition:
                while self._gpu_waiters[0] is not ticket:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ResourceLeaseTimeout("GPU admission queue deadline elapsed")
                    self._gpu_condition.wait(remaining)
                if deadline - time.monotonic() <= 0:
                    raise ResourceLeaseTimeout("GPU admission queue deadline elapsed")
            yield
        finally:
            with self._gpu_condition:
                self._gpu_waiters.remove(ticket)
                self._gpu_condition.notify_all()

    def acquire(self, requires_gpu: bool, timeout: float, local_acquire: Callable[[float], T]) -> T:
        self._verify_owner()
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("admission timeout must be finite and positive")
        deadline = time.monotonic() + timeout
        stack = ExitStack()
        try:
            if requires_gpu:
                from loto.harness.resources.leases import FileResourceLeaseManager

                state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
                if not state.is_absolute():
                    raise ValueError("state directory must be absolute")
                manager = FileResourceLeaseManager((state / "loto-harness" / "leases").resolve())
                stack.enter_context(self._gpu_turn(deadline))
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("shared GPU admission deadline elapsed")
                if self._delegated_fd is None:
                    stack.enter_context(manager.acquire("gpu:0", timeout_seconds=remaining))
                else:
                    from loto.harness.resources.delegation import delegated_gpu_slot

                    assert self._delegated_parent_pid is not None
                    stack.enter_context(
                        delegated_gpu_slot(
                            manager.root,
                            self._delegated_fd,
                            parent_pid=self._delegated_parent_pid,
                            timeout_seconds=remaining,
                        )
                    )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("local admission deadline elapsed")
            lease = local_acquire(remaining)
            with self._guard:
                key = id(lease)
                if key in self._active:
                    raise RuntimeError("local scheduler reused an active lease object")
                self._active[key] = (lease, stack.pop_all())
            return lease
        finally:
            stack.close()

    def release(self, lease: T, local_release: Callable[[T], None]) -> None:
        self._verify_owner()
        key = id(lease)
        with self._guard:
            record = self._active.get(key)
            if record is None or record[0] is not lease or key in self._releasing:
                raise ValueError("lease is not an active lease owned by this scheduler")
            self._releasing.add(key)
        # If local cleanup fails, retain the common lease. Do not permit a new
        # GPU admission while the previous resource's state is uncertain.
        local_release(lease)
        try:
            record[1].close()
        finally:
            with self._guard:
                self._active.pop(key)
                self._releasing.remove(key)
