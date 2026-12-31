"""Bounded scheduling for independent AI workflow runs.

Each coordinator owns its lease heartbeat and durable checkpoint.  A small pool lets a
slow provider request for one run overlap a request for another run without sharing
mutable run state or bypassing the lease fence in ``runs.claim``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from frameflow.ai.coordinator import AICoordinator

if TYPE_CHECKING:
    from frameflow.api.context import AppContext


DEFAULT_AI_CONCURRENCY = 10
MAX_AI_CONCURRENCY = 10
_STOP_JOIN_S = 2.0


class AICoordinatorPool:
    """Run at most ten independent coordinators concurrently.

    ``coordinator_factory`` exists for deterministic lifecycle tests and keeps the pool
    independent of provider calls. Production workers still use ``AICoordinator`` and
    therefore retain its per-run lease, cancellation, and shutdown fencing.
    """

    def __init__(
        self,
        ctx: AppContext,
        *,
        concurrency: int = DEFAULT_AI_CONCURRENCY,
        coordinator_factory: Callable[[AppContext], AICoordinator] = AICoordinator,
    ) -> None:
        if type(concurrency) is not int or not 1 <= concurrency <= MAX_AI_CONCURRENCY:
            raise ValueError(f"AI concurrency must be between 1 and {MAX_AI_CONCURRENCY}")
        self._workers = tuple(coordinator_factory(ctx) for _ in range(concurrency))
        self._lock = threading.Lock()
        self._started = False

    @property
    def workers(self) -> tuple[AICoordinator, ...]:
        """The owned workers, exposed for lifecycle diagnostics and tests."""
        return self._workers

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            for worker in self._workers:
                worker.thread.start()

    def stop(self) -> None:
        with self._lock:
            if not self._started:
                return
            self._started = False
        # Set every stop flag before joining any worker. A slow request in worker 0 must
        # not keep worker 1 processing new claims while shutdown waits for worker 0.
        for worker in self._workers:
            worker.stopping.set()
        # Release every run before waiting: five slow requests share one short wait instead of
        # adding up. A busy database is not asked again, it would block once per worker.
        for worker in self._workers:
            if not worker.interrupt():
                break
        deadline = time.monotonic() + _STOP_JOIN_S
        for worker in self._workers:
            worker.thread.join(timeout=max(0.0, deadline - time.monotonic()))


__all__ = ["DEFAULT_AI_CONCURRENCY", "MAX_AI_CONCURRENCY", "AICoordinatorPool"]
