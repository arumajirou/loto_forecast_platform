"""External runtime, request-gate, and NVIDIA GPU adapters."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import subprocess
import time
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .models import ExternalGateConfig, GpuProbeConfig, HttpRuntimeConfig, LmStudioConfig


class AdapterError(RuntimeError):
    """Raised when an external control-plane dependency violates its contract."""


def _request(url: str, *, method: str, timeout: float) -> tuple[int, str]:
    request = Request(url, method=method)
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - local operator URLs
            return int(response.status), response.read().decode("utf-8", errors="replace")
    except (HTTPError, URLError, TimeoutError) as exc:
        raise AdapterError(f"{method} {url} failed: {exc}") from exc


@dataclass(frozen=True)
class RuntimeIdentitySnapshot:
    running: bool
    body: str
    body_sha256: str


class HttpRuntime:
    def __init__(self, config: HttpRuntimeConfig) -> None:
        self.config = config

    def identity_snapshot(self) -> RuntimeIdentitySnapshot:
        try:
            status, body = _request(
                self.config.running_url,
                method="GET",
                timeout=self.config.timeout_seconds,
            )
        except AdapterError:
            return RuntimeIdentitySnapshot(running=False, body="", body_sha256="")
        running = 200 <= status < 300 and self.config.running_contains in body
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        return RuntimeIdentitySnapshot(running=running, body=body, body_sha256=digest)

    def running(self) -> bool:
        return self.identity_snapshot().running

    def busy(self) -> bool | None:
        if self.config.busy_url is None:
            return None
        try:
            status, body = _request(
                self.config.busy_url,
                method="GET",
                timeout=self.config.timeout_seconds,
            )
        except AdapterError:
            return None
        if not 200 <= status < 300:
            return None
        try:
            slots = json.loads(body)
        except json.JSONDecodeError:
            return None
        if not isinstance(slots, list):
            return None
        any_busy = False
        for slot in slots:
            if not isinstance(slot, dict):
                return None
            processing = slot.get("is_processing")
            if not isinstance(processing, bool):
                return None
            if processing:
                any_busy = True
        return any_busy

    def start(self) -> None:
        status, _ = _request(
            self.config.start_url,
            method=self.config.start_method,
            timeout=self.config.timeout_seconds,
        )
        if not 200 <= status < 300:
            raise AdapterError(f"runtime start returned HTTP {status}")

    def stop(self) -> None:
        status, _ = _request(
            self.config.stop_url,
            method=self.config.stop_method,
            timeout=self.config.timeout_seconds,
        )
        if not 200 <= status < 300:
            raise AdapterError(f"runtime stop returned HTTP {status}")

    def wait_running(self, expected: bool) -> None:
        deadline = time.monotonic() + self.config.transition_timeout_seconds
        while time.monotonic() < deadline:
            if self.running() is expected:
                return
            time.sleep(self.config.poll_interval_seconds)
        raise AdapterError(f"runtime did not reach running={expected}")


class LmStudioRuntime:
    def __init__(self, config: LmStudioConfig) -> None:
        host = urlparse(config.endpoint).hostname or ""
        loopback = host == "localhost"
        if not loopback:
            try:
                loopback = ipaddress.ip_address(host).is_loopback
            except ValueError:
                loopback = False
        if not loopback:
            raise AdapterError("LM Studio endpoint host must be a loopback address")
        self.config = config
        self._stopped = False
        self._recorded_instances: list[tuple[str, str, Any]] = []

    def _token(self) -> str | None:
        if self.config.token_env is None:
            return None
        return os.environ.get(self.config.token_env)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, str]:
        url = self.config.endpoint.rstrip("/") + path
        headers: dict[str, str] = {}
        token = self._token()
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=self.config.timeout_seconds) as response:
                status = int(response.status)
                body = response.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            raise AdapterError(f"{method} {path} returned HTTP {exc.code}") from exc
        except (URLError, TimeoutError) as exc:
            raise AdapterError(f"{method} {path} failed: {type(exc).__name__}") from exc
        return status, body

    @staticmethod
    def _models(body: str) -> list[dict[str, object]]:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise AdapterError("LM Studio models response is not JSON") from exc
        if not isinstance(payload, dict):
            raise AdapterError("LM Studio models response is not an object")
        models = payload.get("models")
        if not isinstance(models, list):
            raise AdapterError("LM Studio models response has no models list")
        return [entry for entry in models if isinstance(entry, dict)]

    def identity_snapshot(self) -> RuntimeIdentitySnapshot:
        try:
            status, body = self._request("GET", "/api/v1/models")
        except AdapterError:
            return RuntimeIdentitySnapshot(running=False, body="", body_sha256="")
        running = False
        if 200 <= status < 300:
            try:
                running = any(
                    isinstance(entry.get("loaded_instances"), list)
                    and len(entry["loaded_instances"]) > 0
                    for entry in self._models(body)
                )
            except AdapterError:
                running = False
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        return RuntimeIdentitySnapshot(running=running, body=body, body_sha256=digest)

    def running(self) -> bool:
        return self.identity_snapshot().running

    def start(self) -> None:
        if not self._stopped:
            raise AdapterError("start() requires a prior stop()")
        for key, _instance_id, context_length in self._recorded_instances:
            self._request(
                "POST",
                "/api/v1/models/load",
                json_body={"model": key, "context_length": context_length},
            )

    def stop(self) -> None:
        _, body = self._request("GET", "/api/v1/models")
        self._stopped = True
        self._recorded_instances = []
        for entry in self._models(body):
            key = entry.get("key")
            if not isinstance(key, str) or key not in self.config.allowed_models:
                continue
            instances = entry.get("loaded_instances")
            if not isinstance(instances, list):
                continue
            for instance in instances:
                if not isinstance(instance, dict):
                    continue
                instance_id = instance.get("id")
                if not isinstance(instance_id, str):
                    continue
                config = instance.get("config")
                context_length = config.get("context_length") if isinstance(config, dict) else None
                self._recorded_instances.append((key, instance_id, context_length))
                self._request(
                    "POST",
                    "/api/v1/models/unload",
                    json_body={"instance_id": instance_id},
                )

    def wait_running(self, expected: bool) -> None:
        deadline = time.monotonic() + self.config.transition_timeout_seconds
        while time.monotonic() < deadline:
            if self.running() is expected:
                return
            time.sleep(self.config.poll_interval_seconds)
        raise AdapterError(f"runtime did not reach running={expected}")


class ExternalGate:
    def __init__(self, config: ExternalGateConfig) -> None:
        self.config = config

    def _post(self, url: str) -> None:
        status, _ = _request(url, method="POST", timeout=self.config.timeout_seconds)
        if not 200 <= status < 300:
            raise AdapterError(f"gate POST {url} returned HTTP {status}")

    def _status(self) -> dict[str, object]:
        status, body = _request(
            self.config.status_url,
            method="GET",
            timeout=self.config.timeout_seconds,
        )
        if not 200 <= status < 300:
            raise AdapterError(f"gate status returned HTTP {status}")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise AdapterError("gate status is not JSON") from exc
        if not isinstance(payload, dict):
            raise AdapterError("gate status JSON is not an object")
        return payload

    def status(self) -> dict[str, object]:
        """Return the live gate state without changing admission control."""

        return self._status()

    def drain_and_close(self) -> None:
        self._post(self.config.quiesce_url)
        deadline = time.monotonic() + self.config.drain_timeout_seconds
        while time.monotonic() < deadline:
            payload = self._status()
            raw = payload.get(self.config.in_flight_field)
            if isinstance(raw, int) and raw == 0:
                self._post(self.config.close_url)
                return
            time.sleep(self.config.poll_interval_seconds)
        raise AdapterError("request gate did not drain to exact zero in-flight requests")

    def open(self) -> None:
        self._post(self.config.open_url)


@dataclass(frozen=True)
class GpuSnapshot:
    index: int
    uuid: str
    memory_used_mib: int
    memory_free_mib: int
    memory_total_mib: int


@dataclass(frozen=True)
class GpuProcessSnapshot:
    gpu_uuid: str
    pid: int
    process_name: str
    used_memory_mib: int | None


class NvidiaSmiProbe:
    def __init__(self, config: GpuProbeConfig) -> None:
        self.config = config

    def _query(self, query: str, *, deadline: float | None = None) -> str:
        timeout = 5.0
        if deadline is not None:
            if not math.isfinite(deadline):
                raise AdapterError("GPU probe deadline must be finite")
            timeout = min(timeout, deadline - time.monotonic())
        if not math.isfinite(timeout) or timeout <= 0:
            raise AdapterError("GPU probe deadline elapsed")
        try:
            result = subprocess.run(
                ["nvidia-smi", query, "--format=csv,noheader,nounits"],
                check=True,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
            raise AdapterError(f"nvidia-smi query failed: {type(exc).__name__}") from exc
        if deadline is not None and time.monotonic() >= deadline:
            raise AdapterError("GPU probe deadline elapsed")
        return result.stdout

    def snapshot(self, *, deadline: float | None = None) -> GpuSnapshot:
        output = self._query(
            "--query-gpu=index,uuid,memory.used,memory.free,memory.total", deadline=deadline
        )
        matches: list[GpuSnapshot] = []
        for line in output.splitlines():
            if not line.strip():
                continue
            fields = [item.strip() for item in line.split(",")]
            try:
                if len(fields) != 5:
                    raise ValueError("unexpected field count")
                index = int(fields[0])
                used, free, total = map(int, fields[2:])
                if index < 0 or not fields[1] or min(used, free) < 0 or total <= 0:
                    raise ValueError("invalid GPU values")
                if used > total or free > total:
                    raise ValueError("invalid GPU memory")
            except ValueError as exc:
                raise AdapterError("malformed nvidia-smi GPU output") from exc
            if index == self.config.index:
                matches.append(GpuSnapshot(index, fields[1], used, free, total))
        if len(matches) != 1:
            raise AdapterError(
                f"nvidia-smi did not report exactly one GPU index {self.config.index}"
            )
        return matches[0]

    def processes(
        self, *, gpu_uuid: str | None = None, deadline: float | None = None
    ) -> list[GpuProcessSnapshot]:
        target_uuid = gpu_uuid or self.snapshot(deadline=deadline).uuid
        output = self._query(
            "--query-compute-apps=gpu_uuid,pid,process_name,used_gpu_memory", deadline=deadline
        )
        rows: list[GpuProcessSnapshot] = []
        for line in output.splitlines():
            if not line.strip():
                continue
            fields = [item.strip() for item in line.split(",")]
            try:
                if len(fields) != 4 or not fields[0] or not fields[2]:
                    raise ValueError("invalid process fields")
                pid = int(fields[1])
                if pid <= 0:
                    raise ValueError("invalid process PID")
                used: int | None = None
                if fields[3] not in {"[N/A]", "N/A", "[Not Supported]"}:
                    used = int(fields[3])
                    if used < 0:
                        raise ValueError("negative process memory")
            except ValueError as exc:
                raise AdapterError("malformed nvidia-smi process output") from exc
            if fields[0] == target_uuid:
                rows.append(GpuProcessSnapshot(fields[0], pid, fields[2], used))
        return rows

    def _deadline(self) -> float:
        timeout = self.config.free_timeout_seconds
        interval = self.config.poll_interval_seconds
        if not math.isfinite(timeout) or timeout <= 0:
            raise AdapterError("GPU free timeout must be finite and positive")
        if not math.isfinite(interval) or interval <= 0:
            raise AdapterError("GPU poll interval must be finite and positive")
        return time.monotonic() + timeout

    def wait_free(self) -> GpuSnapshot:
        deadline = self._deadline()
        stable = 0
        latest: GpuSnapshot | None = None
        while time.monotonic() < deadline:
            latest = self.snapshot(deadline=deadline)
            if latest.memory_used_mib <= self.config.max_memory_used_mib_when_free:
                stable += 1
                if stable >= self.config.stable_samples and time.monotonic() < deadline:
                    return latest
            else:
                stable = 0
            remaining = deadline - time.monotonic()
            time.sleep(max(0.0, min(self.config.poll_interval_seconds, remaining)))
        raise AdapterError(
            "GPU did not become stably free below "
            f"{self.config.max_memory_used_mib_when_free} MiB; latest={latest}"
        )

    def wait_for_baseline(
        self,
        *,
        baseline: GpuSnapshot,
        baseline_pids: set[int],
        tolerance_mib: int,
    ) -> GpuSnapshot:
        deadline = self._deadline()
        stable = 0
        latest: GpuSnapshot | None = None
        while time.monotonic() < deadline:
            latest = self.snapshot(deadline=deadline)
            if latest.uuid != baseline.uuid:
                raise AdapterError("GPU identity changed during baseline verification")
            current_pids = {
                process.pid for process in self.processes(gpu_uuid=baseline.uuid, deadline=deadline)
            }
            memory_ok = latest.memory_used_mib <= baseline.memory_used_mib + tolerance_mib
            pids_ok = current_pids == baseline_pids
            if memory_ok and pids_ok:
                stable += 1
                if stable >= self.config.stable_samples and time.monotonic() < deadline:
                    return latest
            else:
                stable = 0
            remaining = deadline - time.monotonic()
            time.sleep(max(0.0, min(self.config.poll_interval_seconds, remaining)))
        raise AdapterError(
            "GPU did not return to coexist baseline; "
            f"baseline_used={baseline.memory_used_mib}, latest={latest}, "
            f"baseline_pids={sorted(baseline_pids)}"
        )
