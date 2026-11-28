from __future__ import annotations

import asyncio
import math
import os
from collections.abc import AsyncIterator, Awaitable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import TypeVar

from .leases import FileResourceLeaseManager

T = TypeVar("T")


class ResourceScheduler:
    """Bounded CPU workers and one advisory GPU lease across harness roles."""

    def __init__(
        self,
        *,
        cpu_workers: int = 8,
        llm_gpu_slots: int = 1,
        embedding_gpu_slots: int = 1,
        lease_root: str | Path | None = None,
    ) -> None:
        if not 1 <= cpu_workers <= 8:
            raise ValueError("cpu_workers must be in [1, 8]")
        if llm_gpu_slots != 1 or embedding_gpu_slots != 1:
            raise ValueError("GPU slot counts must both be one")
        gpu = asyncio.Semaphore(1)
        self._semaphores = {
            "cpu": asyncio.Semaphore(cpu_workers),
            "llm_gpu": gpu,
            "embedding_gpu": gpu,
            "forecast_gpu": gpu,
        }
        root = lease_root
        if root is None:
            state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
            root = state / "loto-harness" / "leases"
        self._lease_root = Path(root).resolve()
        self._active = {key: 0 for key in self._semaphores}
        self._peaks = {key: 0 for key in self._semaphores}

    @asynccontextmanager
    async def slot(self, resource: str, *, timeout_seconds: float = 300) -> AsyncIterator[None]:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        try:
            semaphore = self._semaphores[resource]
        except KeyError as exc:
            raise ValueError(f"unknown resource: {resource}") from exc
        async with AsyncExitStack() as stack:
            # Bound admission only, not the job's execution time.
            async with asyncio.timeout(timeout_seconds):
                await stack.enter_async_context(semaphore)
                if resource != "cpu":
                    manager = FileResourceLeaseManager(self._lease_root)
                    await stack.enter_async_context(
                        manager.acquire_async("gpu:0", timeout_seconds=timeout_seconds)
                    )
            self._active[resource] += 1
            self._peaks[resource] = max(self._peaks[resource], self._active[resource])
            try:
                yield
            finally:
                self._active[resource] -= 1

    async def run(self, resource: str, awaitable: Awaitable[T]) -> T:
        async with self.slot(resource):
            return await awaitable

    def snapshot(self) -> dict[str, dict[str, int]]:
        return {
            key: {"active": self._active[key], "peak": self._peaks[key]} for key in self._semaphores
        }
