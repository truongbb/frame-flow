"""Cross-thread and cross-process locks for app-data operations."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import portalocker

_thread_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def _thread_lock(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _guard:
        return _thread_locks.setdefault(key, threading.Lock())


class LockTimeout(TimeoutError):
    pass


@contextmanager
def app_data_lock(path: Path, *, timeout_s: float) -> Iterator[None]:
    """Hold a process-wide thread lock, then a portalocker file lock, at ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tlock = _thread_lock(path)
    if not tlock.acquire(timeout=timeout_s):
        raise LockTimeout(str(path))
    try:
        try:
            flock = portalocker.Lock(str(path), mode="a", timeout=timeout_s, check_interval=0.05)
            flock.acquire()
        except portalocker.exceptions.LockException as exc:
            raise LockTimeout(str(path)) from exc
        try:
            yield
        finally:
            flock.release()
    finally:
        tlock.release()
