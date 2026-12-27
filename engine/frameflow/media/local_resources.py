"""One owner for local model memory: the in-process heavy-model lease and the Ollama daemon.

``HeavyModelLease`` keeps at most one resident heavy model (F5-TTS) and lets transient heavy
loads (Whisper, HDemucs) take memory exclusively. Acquiring a different model releases the
previous holder (references dropped, ``gc.collect()``, the torch device cache emptied), never
while that holder is inside inference. A resident model is also released after
``idle_s`` without use.

``LocalResourcePolicy`` crosses the daemon boundary (R2-6): before any heavy in-process load it
asks Ollama to unload every model it reports loaded; before any Ollama call it releases the
resident in-process model. Unload requests are best effort. F5 and new Ollama calls separately
require available RAM, storage and swap headroom; a failed resource probe refuses inference.
"""

from __future__ import annotations

import gc
import logging
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import psutil

from frameflow.errors import FrameFlowError, LocalProviderUnavailable, TtsLocalOom

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from frameflow.jobs.handlers import JobContext


@dataclass
class _JobResources:
    ctx: JobContext
    remaining_wait_s: float = 15 * 60


_job_resources: ContextVar[_JobResources | None] = ContextVar("job_resources", default=None)


def resource_progress(message: str) -> None:
    state = _job_resources.get()
    if state is not None:
        state.ctx.progress(float(getattr(state.ctx, "last_work_fraction", 0.0)), message)


def resource_recovery_enabled() -> bool:
    return _job_resources.get() is not None


@contextmanager
def job_resource_scope(ctx: JobContext) -> Iterator[None]:
    """Drop job-owned models before the worker publishes completion/starts its successor."""
    token = _job_resources.set(_JobResources(ctx))
    try:
        yield
    finally:
        try:
            if str(ctx.job.kind) in {"extract", "separate", "tts", "render", "preview_render"}:
                policy = local_resources()
                if policy.lease.resident is not None:
                    resource_progress("Finalizing · Releasing model memory")
                    policy.lease.release()
                gc.collect()
                empty_device_cache()
        finally:
            _job_resources.reset(token)

DEFAULT_IDLE_S = 600.0
GIB = 1024**3
MIN_TTS_LOAD_AVAILABLE_BYTES = 2 * GIB
MIN_TTS_INFERENCE_AVAILABLE_BYTES = int(0.75 * GIB)
MIN_TTS_FREE_DISK_BYTES = 8 * GIB
MAX_TTS_SWAP_FRACTION = 0.85


@dataclass(frozen=True)
class ResourceSnapshot:
    total_memory_bytes: int
    available_memory_bytes: int
    swap_total_bytes: int
    swap_used_bytes: int
    free_disk_bytes: int
    memory_pressure: str | None = None
    dynamic_swap: bool = False


def probe_system_resources(path: Path | None = None) -> ResourceSnapshot:
    """Read OS counters without importing torch, allocating tensors or exercising memory."""
    memory = psutil.virtual_memory()
    swap = psutil.swap_memory()
    disk = shutil.disk_usage(path or Path.home())
    pressure = None
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=1, check=True,
            )
            pressure = {1: "normal", 2: "warning", 4: "critical"}.get(int(result.stdout.strip()))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return ResourceSnapshot(memory.total, memory.available, swap.total, swap.used, disk.free,
                            pressure, sys.platform == "darwin")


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
        self._exclusive_name: str | None = None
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
        evict_on_error: bool = False,
    ) -> Iterator[T]:
        """Borrow the resident model ``name``, loading it (and evicting another) if needed."""
        with self._cond:
            while self._exclusive or (self._holder is not None and self._holder.in_use > 0):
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
        failed = False
        try:
            yield holder.value  # type: ignore[misc]  # the holder stores what load() returned
        except BaseException:
            failed = True
            raise
        finally:
            with self._cond:
                holder.in_use -= 1
                holder.last_used = self._clock()
                if failed and evict_on_error and self._holder is holder:
                    self._drop_locked()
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
            self._exclusive_name = name
        try:
            if before_load is not None:
                before_load()
            yield
        finally:
            with self._cond:
                self._exclusive -= 1
                self._exclusive_name = None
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

    def probe(
        self, match: Callable[[str], bool], *, timeout_s: float = 2.0
    ) -> Literal["absent", "idle", "busy"]:
        """Whether a matching resident model could be dropped right now; a matching transient one is busy.

        A load keeps the lock for as long as it takes, so an unanswered probe reads as busy.
        """
        if not self._cond.acquire(timeout=timeout_s):
            return "busy"
        try:
            if self._exclusive_name is not None and match(self._exclusive_name):
                return "busy"
            holder = self._holder
            if holder is None or not match(holder.name):
                return "absent"
            return "busy" if holder.in_use else "idle"
        finally:
            self._cond.release()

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
        self,
        lease: HeavyModelLease,
        *,
        ollama_unload: Callable[[], None] | None = None,
        resource_probe: Callable[[Path | None], ResourceSnapshot] = probe_system_resources,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.lease = lease
        self.ollama_unload = ollama_unload
        self.resource_probe = resource_probe
        self.monotonic = monotonic

    def wait_for_capacity(self, check: Callable[[], ResourceSnapshot], *, timeout_s: float = 900) -> ResourceSnapshot:
        """Cancellable resource admission; all waits of one job share a 15-minute budget."""
        state = _job_resources.get()
        if state is None:
            return check()
        start = self.monotonic()
        deadline = start + min(timeout_s, state.remaining_wait_s)
        waited = False
        try:
            while True:
                state.ctx.cancel.raise_if_cancelled()
                try:
                    snapshot = check()
                except (TtsLocalOom, LocalProviderUnavailable) as exc:
                    reason = getattr(exc, "wait_reason", None) or "system resources"
                    remaining = deadline - self.monotonic()
                    if remaining <= 0:
                        raise type(exc)(f"Initialization timed out after waiting up to 15 minutes for {reason}. Completed voice segments are kept; retry when more is available.") from None
                    waited = True
                    resource_progress(f"Initializing · Waiting for {reason} ({int(self.monotonic() - start)}s / 15 min)")
                    state.ctx.cancel.wait(min(2.0, remaining))
                    continue
                return snapshot
        finally:
            if waited:
                state.remaining_wait_s = max(0, state.remaining_wait_s - (self.monotonic() - start))

    def _require_capacity(
        self,
        path: Path,
        *,
        loading: bool,
        workload: str,
        failure: Callable[[str], FrameFlowError],
    ) -> ResourceSnapshot:
        """Refuse local inference when system headroom is unsafe.

        These conservative admission thresholds are a safety policy, not a guarantee that
        any model/input fits. The device allocator limit and OOM cleanup remain necessary.
        """
        try:
            snapshot = self.resource_probe(path)
        except Exception:  # noqa: BLE001 - inability to check headroom must refuse inference
            raise failure(
                f"{workload} paused because system memory and disk headroom could not be checked. "
                "Check available memory and free storage, then retry this step."
            ) from None
        minimum = MIN_TTS_LOAD_AVAILABLE_BYTES if loading else MIN_TTS_INFERENCE_AVAILABLE_BYTES

        def short(message: str, reason: str) -> FrameFlowError:
            # wait_reason names the shortfall in the job's progress line while it waits.
            exc = failure(message)
            exc.wait_reason = reason  # type: ignore[attr-defined]
            return exc

        if snapshot.memory_pressure == "critical":
            raise short(f"{workload} paused: system memory pressure is critical. Close other apps, then retry.",
                        "memory pressure to fall (it is critical)")
        if snapshot.available_memory_bytes < minimum:
            free_mem = snapshot.available_memory_bytes / GIB
            raise short(
                f"{workload} paused: only {free_mem:.1f} GiB "
                f"of system memory is available; at least {minimum / GIB:g} GiB is required "
                "for this step. Close memory-heavy apps, then retry this step.",
                f"free memory: {free_mem:.1f} GiB available, {minimum / GIB:g} GiB needed",
            )
        if snapshot.free_disk_bytes < MIN_TTS_FREE_DISK_BYTES:
            free_disk = snapshot.free_disk_bytes / GIB
            raise short(
                f"{workload} paused: only {free_disk:.1f} GiB of storage is free; at least "
                f"{MIN_TTS_FREE_DISK_BYTES / GIB:g} GiB is needed for temporary files and system "
                "swap. Free disk space, then retry this step.",
                f"free disk space: {free_disk:.1f} GiB free, {MIN_TTS_FREE_DISK_BYTES / GIB:g} GiB needed",
            )
        if (
            snapshot.swap_used_bytes >= 2 * GIB
            and (not snapshot.dynamic_swap or snapshot.memory_pressure is None)
            and snapshot.swap_total_bytes > 0
            and snapshot.swap_used_bytes / snapshot.swap_total_bytes >= MAX_TTS_SWAP_FRACTION
        ):
            raise short(
                f"{workload} paused: system swap is nearly full. Close memory-heavy apps "
                "and wait for memory pressure to fall; restart the computer if it stays high, "
                "then retry this step.",
                "system swap to free up",
            )
        return snapshot

    def require_tts_capacity(self, path: Path, *, loading: bool) -> ResourceSnapshot:
        def check() -> ResourceSnapshot:
            return self._require_capacity(path, loading=loading, workload="Local voice", failure=TtsLocalOom)
        # A resident model must be released before waiting for memory it occupies.
        return self.wait_for_capacity(check) if loading else check()

    def before_heavy_load(self) -> None:
        """Before F5/Whisper/HDemucs load: ask Ollama to unload what it holds."""
        if self.ollama_unload is not None:
            try:
                self.ollama_unload()
            except Exception:
                log.debug("Ollama unload request failed", exc_info=True)
        state = _job_resources.get()
        if state is not None:
            self.wait_for_capacity(lambda: self._require_capacity(state.ctx.project_root, loading=True,
                                  workload="Local processing", failure=TtsLocalOom))

    def before_ollama_call(self) -> None:
        """Compatibility hook: callers should use ``ollama_scope`` around the whole call."""
        self.lease.release()

    @contextmanager
    def ollama_scope(self, *, model_loaded: bool | Callable[[], bool] = False) -> Iterator[None]:
        """Serialize an entire Ollama operation against heavy in-process inference."""
        from frameflow.media.compute import external_gpu_scope

        state = _job_resources.get()
        with external_gpu_scope(state.ctx.cancel if state else None), self.lease.exclusive("ollama"):
            loaded = model_loaded() if callable(model_loaded) else model_loaded
            self.wait_for_capacity(lambda: self._require_capacity(
                Path.home(),
                loading=not loaded,
                workload="Local translation",
                failure=LocalProviderUnavailable,
            ))
            yield

    @contextmanager
    def exclusive_heavy(self, name: str) -> Iterator[None]:
        with self.lease.exclusive(name, before_load=self.before_heavy_load):
            yield


_lock = threading.Lock()
_policy: LocalResourcePolicy | None = None


def local_resources() -> LocalResourcePolicy:
    """The process-wide policy (created lazily; startup wires the Ollama unloader)."""
    from frameflow.media.compute import current_task

    global _policy
    with _lock:
        if _policy is None:
            _policy = LocalResourcePolicy(HeavyModelLease())
        base = _policy
    task = current_task()
    if task is not None and task.isolated:
        if task.resource_policy is None:
            # CPU overflow jobs own separate models; their teardown cannot evict another
            # video's accelerator model. compute.py arbitrates GPU admission process-wide.
            task.resource_policy = LocalResourcePolicy(
                HeavyModelLease(start_timers=False),
                ollama_unload=base.ollama_unload,
                resource_probe=base.resource_probe,
                monotonic=base.monotonic,
            )
        assert isinstance(task.resource_policy, LocalResourcePolicy)
        return task.resource_policy
    return base


def unload_for_accelerator() -> None:
    """Only GPU model owners evict Ollama; CPU overflow work must leave it alone."""
    policy = _policy
    if policy is not None and policy.ollama_unload is not None:
        try:
            policy.ollama_unload()
        except Exception:
            log.debug("Ollama unload request failed", exc_info=True)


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
