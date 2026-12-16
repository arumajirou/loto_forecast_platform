from __future__ import annotations

import threading
import time
from contextlib import contextmanager

import pytest

from loto.harness.resources.admission import SharedGpuAdmission
from loto.harness.resources.leases import FileResourceLeaseManager


def test_gpu_waiters_enter_shared_lock_in_arrival_order(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    admission = SharedGpuAdmission()
    manager = FileResourceLeaseManager(tmp_path / "loto-harness" / "leases")
    original = FileResourceLeaseManager.acquire
    first_attempt, second_attempt = threading.Event(), threading.Event()
    first_owned, release_first = threading.Event(), threading.Event()
    errors = []
    order = []

    @contextmanager
    def observed(self, resource, **kwargs):
        name = threading.current_thread().name
        if name == "first":
            first_attempt.set()
        elif name == "second":
            second_attempt.set()
        with original(self, resource, **kwargs) as path:
            yield path

    monkeypatch.setattr(FileResourceLeaseManager, "acquire", observed)

    def worker(name):
        try:
            lease = admission.acquire(True, 3, lambda _: object())
            try:
                order.append(name)
                if name == "first":
                    first_owned.set()
                    assert release_first.wait(2)
            finally:
                admission.release(lease, lambda _: None)
        except BaseException as exc:
            errors.append(exc)

    first = threading.Thread(target=worker, args=("first",), name="first")
    second = threading.Thread(target=worker, args=("second",), name="second")
    try:
        with manager.acquire("gpu:0"):
            first.start()
            assert first_attempt.wait(1)
            second.start()
            assert not second_attempt.wait(0.15), "second waiter bypassed admission queue"
            cpu = admission.acquire(False, 0.5, lambda _: object())
            admission.release(cpu, lambda _: None)
        assert first_owned.wait(1)
    finally:
        release_first.set()
        for thread in (first, second):
            if thread.ident is not None:
                thread.join(4)
    assert not first.is_alive() and not second.is_alive()
    assert not errors
    assert order == ["first", "second"]


def test_timed_out_waiter_does_not_strand_queue(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    admission = SharedGpuAdmission()
    manager = FileResourceLeaseManager(tmp_path / "loto-harness" / "leases")
    started = threading.Event()
    original = FileResourceLeaseManager.acquire
    errors = []

    @contextmanager
    def observed(self, resource, **kwargs):
        if threading.current_thread().name == "holder":
            started.set()
        with original(self, resource, **kwargs) as path:
            yield path

    monkeypatch.setattr(FileResourceLeaseManager, "acquire", observed)

    def worker():
        try:
            lease = admission.acquire(True, 2, lambda _: object())
            admission.release(lease, lambda _: None)
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=worker, name="holder")
    try:
        with manager.acquire("gpu:0"):
            thread.start()
            assert started.wait(1)
            before = time.monotonic()
            with pytest.raises(TimeoutError):
                admission.acquire(True, 0.05, lambda _: pytest.fail("unexpected acquire"))
            assert time.monotonic() - before < 0.5
    finally:
        if thread.ident is not None:
            thread.join(3)
    assert not thread.is_alive()
    assert not errors
    lease = admission.acquire(True, 1, lambda _: object())
    admission.release(lease, lambda _: None)


def test_same_scheduler_conflict_preserves_lease_timeout_type(monkeypatch, tmp_path):
    from loto.harness.resources.leases import ResourceLeaseTimeout

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    admission = SharedGpuAdmission()
    first = admission.acquire(True, 1, lambda _: object())
    try:
        with pytest.raises(ResourceLeaseTimeout):
            admission.acquire(True, 0.03, lambda _: pytest.fail("overlapping GPU lease"))
    finally:
        admission.release(first, lambda _: None)
    second = admission.acquire(True, 1, lambda _: object())
    admission.release(second, lambda _: None)
