"""One owner for local model memory: the in-process heavy-model lease and the Ollama daemon.

``HeavyModelLease`` keeps at most one resident heavy model (F5-TTS) and lets transient heavy
loads (Whisper, HDemucs) take memory exclusively. Acquiring a different model releases the
previous holder (references dropped, ``gc.collect()``, the torch device cache emptied), never
while that holder is inside inference. A resident model is also released after
``idle_s`` without use.

``LocalResourcePolicy`` crosses the daemon boundary (R2-6): before any heavy in-process load it
asks Ollama to unload every model it reports loaded; before any Ollama call it releases the
resident in-process model. Both directions are best effort: a failure never fails the job.
"""

from __future__ import annotations

import gc
import logging
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_IDLE_S = 600.0


def empty_device_cache() -> None:
    """Return freed accelerator memory to the system; never imports torch itself."""
    torch: Any = sys.modules.get("torch")
    if torch is None:
        return
    try:
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        log.debug("Device cache release failed", exc_info=True)


@dataclass
class _Holder:
    name: str
    value: object
    close: Callable[[object], None] | None
    in_use: int = 0
    last_used: float = 0.0


class HeavyModelLease:
    def __init__(
        self,
        *,
        idle_s: float = DEFAULT_IDLE_S,
        clock: Callable[[], float] = time.monotonic,
        release_memory: Callable[[], None] = empty_device_cache,
        start_timers: bool = True,
    ) -> None:
        self.idle_s = idle_s
        self._clock = clock
        self._release_memory = release_memory
        self._start_timers = start_timers
        self._cond = threading.Condition()
        self._holder: _Holder | None = None
        self._exclusive = 0
        self._timer: threading.Timer | None = None

    # -- introspection ---------------------------------------------------------------------

    @property
    def resident(self) -> str | None:
        with self._cond:
            return self._holder.name if self._holder else None

    # -- resident models ---------------------------------------------------------------------

    @contextmanager
    def use[T](
        self,
        name: str,
        load: Callable[[], T],
        *,
        before_load: Callable[[], None] | None = None,
        close: Callable[[object], None] | None = None,
    ) -> Iterator[T]:
        """Borrow the resident model ``name``, loading it (and evicting another) if needed."""
        with self._cond:
            while self._exclusive or (
                self._holder is not None and self._holder.name != name and self._holder.in_use > 0
            ):
                self._cond.wait()
            if self._holder is not None and self._holder.name != name:
                self._drop_locked()
            if self._holder is None:
                if before_load is not None:
                    before_load()
                value: object = load()
                self._holder = _Holder(name, value, close)
            holder = self._holder
            holder.in_use += 1
        try:
            yield holder.value  # type: ignore[misc]  # the holder stores what load() returned
        finally:
            with self._cond:
                holder.in_use -= 1
                holder.last_used = self._clock()
                self._cond.notify_all()
            self._schedule_idle_release()

    @contextmanager
    def exclusive(
        self, name: str, *, before_load: Callable[[], None] | None = None
    ) -> Iterator[None]:
        """A transient heavy model (owned by its caller): evict the resident one first."""
        with self._cond:
            # Exclusive users (Ollama calls, Whisper, HDemucs) are mutually exclusive.
            while self._exclusive or (self._holder is not None and self._holder.in_use > 0):
                self._cond.wait()
            self._drop_locked()
            self._exclusive += 1
        try:
            if before_load is not None:
                before_load()
            yield
        finally:
            with self._cond:
                self._exclusive -= 1
                self._cond.notify_all()
            log.debug("Released exclusive heavy model %s", name)

    # -- release -----------------------------------------------------------------------------

    def release(self, name: str | None = None) -> bool:
        """Drop the resident model (only ``name`` if given) unless it is inside inference."""
        with self._cond:
            holder = self._holder
            if holder is None or (name is not None and holder.name != name) or holder.in_use:
                return False
            self._drop_locked()
            return True

    def release_idle(self) -> bool:
        with self._cond:
            holder = self._holder
            if holder is None or holder.in_use or self._clock() - holder.last_used < self.idle_s:
                return False
            self._drop_locked()
            return True

    def _drop_locked(self) -> None:
        holder, self._holder = self._holder, None
        if holder is None:
            return
        if holder.close is not None:
            try:
                holder.close(holder.value)
            except Exception:
                log.debug("Heavy model close failed", exc_info=True)
        del holder
        gc.collect()
        self._release_memory()

    def _schedule_idle_release(self) -> None:
        if not self._start_timers:
            return
        with self._cond:
            if self._timer is not None:
                self._timer.cancel()
            timer = threading.Timer(self.idle_s + 0.5, self.release_idle)
            timer.daemon = True
            self._timer = timer
        timer.start()


class LocalResourcePolicy:
    def __init__(
        self, lease: HeavyModelLease, *, ollama_unload: Callable[[], None] | None = None
    ) -> None:
        self.lease = lease
        self.ollama_unload = ollama_unload

    def before_heavy_load(self) -> None:
        """Before F5/Whisper/HDemucs load: ask Ollama to unload what it holds."""
        if self.ollama_unload is None:
            return
        try:
            self.ollama_unload()
        except Exception:
            log.debug("Ollama unload request failed", exc_info=True)

    def before_ollama_call(self) -> None:
        """Compatibility hook: callers should use ``ollama_scope`` around the whole call."""
        self.lease.release()

    @contextmanager
    def ollama_scope(self) -> Iterator[None]:
        """Serialize an entire Ollama operation against heavy in-process inference."""
        with self.lease.exclusive("ollama"):
            yield

    @contextmanager
    def exclusive_heavy(self, name: str) -> Iterator[None]:
        with self.lease.exclusive(name, before_load=self.before_heavy_load):
            yield


_lock = threading.Lock()
_policy: LocalResourcePolicy | None = None


def local_resources() -> LocalResourcePolicy:
    """The process-wide policy (created lazily; startup wires the Ollama unloader)."""
    global _policy
    with _lock:
        if _policy is None:
            _policy = LocalResourcePolicy(HeavyModelLease())
        return _policy


def configure_local_resources(policy: LocalResourcePolicy | None) -> None:
    global _policy
    with _lock:
        _policy = policy


@contextmanager
def heavy_model_scope(name: str, heavy: bool) -> Iterator[None]:
    """Exclusive heavy-model memory for a transient model (Whisper, HDemucs) when ``heavy``."""
    if not heavy:
        yield
        return
    with local_resources().exclusive_heavy(name):
        yield
