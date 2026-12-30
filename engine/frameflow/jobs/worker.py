"""One queue owner with bounded execution slots and one running step per video.

The worker implements M2's JobContext (``WorkerJobContext``), dispatches through M2's handler
registry and ``run_handler``, and applies the outcome through M1's job service in one
transaction whose decision is taken before the transition (cancel wins; unresolved provider
requests force ``waiting_review``). It never re-invokes a handler to persist a result.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import psutil

from frameflow.db.connection import Database
from frameflow.db.repositories.extractions import get_extraction_config
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import (
    MAINTENANCE_KINDS,
    count_queued_jobs,
    get_job,
    list_job_attempts,
    next_queued_jobs,
    queued_job_keys,
)
from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.provider_requests import list_unresolved_provider_requests
from frameflow.db.repositories.sources import get_source_video, mark_sources_status
from frameflow.domain.enums import JobAttemptState, JobKind, JobState, SourceStatus
from frameflow.domain.job import Job, JobAttempt
from frameflow.domain.time import Clock
from frameflow.errors import DatabaseBusy, ErrorCode, FrameFlowError, InvalidStateTransition
from frameflow.jobs import handlers
from frameflow.jobs.batch_status import refresh_source_batch
from frameflow.jobs.context import WorkerJobContext
from frameflow.jobs.handlers import CancelToken, HandlerResult, JobHandler, run_handler
from frameflow.jobs.policy import (
    automatic_retries_exhausted,
    exhausted_detail,
    retry_plan_for_history,
    user_retry_boundary,
)
from frameflow.jobs.priority import physical_cores
from frameflow.jobs.service import retry_job, start_attempt, transition_job
from frameflow.jobs.video_logs import video_log_scope, write_video_log
from frameflow.logging.redaction import redact
from frameflow.media.compute import TaskCompute, task_compute_scope
from frameflow.media.local_resources import job_resource_scope
from frameflow.security.paths import resolve_project_path
from frameflow.services.project_folder import unavailable_project_ids

log = logging.getLogger(__name__)

_FAILED_ATTEMPT_CODES = frozenset(
    {ErrorCode.SPEND_CAP_REACHED, ErrorCode.SPEND_PRICE_UNKNOWN, ErrorCode.SPEND_LIMIT_UNSET}
)
APPLY_RETRIES = 5

# Kinds whose work keeps processor cores busy for most of the step (OCR/ASR, source
# separation, local voices, and the libx264 encodes: final render, preview, proxy). They share
# the CPU job budget below.
CPU_HEAVY_KINDS: tuple[str, ...] = (
    JobKind.extract,
    JobKind.separate,
    JobKind.tts,
    JobKind.render,
    JobKind.preview_render,
    JobKind.proxy,
)
# Network-bound: they wait on the video host, not the processor or memory. They have their own
# threads and cap, so neither they nor the other steps can use up each other's slots.
DOWNLOAD_KINDS: tuple[str, ...] = (JobKind.download,)
DOWNLOAD_SLOTS = 8
# Translations through the local Ollama daemon run one at a time (external_gpu_scope); more
# than this would only hold worker slots while waiting.
OLLAMA_TRANSLATE_SLOTS = 2
# How many queued jobs one claim looks at past the head (which may not fit).
CANDIDATE_SCAN = 20
# The proxy that makes a video usable is often instant; one may run beside a full CPU budget.
PREP_KINDS: tuple[str, ...] = (JobKind.proxy,)
# Memory (GiB) a job of each kind needs above the 2 GiB kept free for the system. Downloads and
# cloud translations only wait on the network: they never wait for memory.
_JOB_RAM_GIB: dict[str, float] = {
    "tts": 2, "separate": 2, "extract": 1, "render": .5, "preview_render": .5, "download": 0, "translate": 0,
}
_DEFAULT_RAM_GIB = .25
# Extraction with speech recognition also loads a Whisper model.
ASR_EXTRACT_RAM_GIB = 2.5
_ASR_MODES = frozenset({"asr", "hybrid"})
SYSTEM_RESERVE_GIB = 2.0
# The single extra proxy (0.25 GiB) may use half of that reserve: with one speech job resident a
# 16 GB Mac hovers near 2.2-2.7 GiB available, and the video stays locked until its proxy ends.
PREP_RESERVE_GIB = 1.0
# A just-claimed job has not loaded its models yet: available memory does not show it.
WARMUP_S = 60.0
# A head job kept out by memory for this long gets its memory kept free for it.
STARVATION_S = 60.0


# Which jobs a worker thread claims. "any" is the serial worker (one slot for everything).
Lane = Literal["any", "general", "prep", "download"]
_LANE_KINDS: dict[Lane, tuple[str, ...]] = {"prep": PREP_KINDS, "download": DOWNLOAD_KINDS}


def _all_kinds_except(kinds: tuple[str, ...]) -> set[str]:
    return {str(k) for k in JobKind} - {str(k) for k in kinds}


@dataclass(frozen=True)
class JobNeed:
    ram_gib: float
    uses_ollama: bool = False


def attempt_state_for(result: HandlerResult) -> JobAttemptState:
    """R26 attempt-state mapping for an applied handler result."""
    if result.state == "waiting_review":
        if result.error_code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN:
            return JobAttemptState.outcome_unknown
        if result.error_code in _FAILED_ATTEMPT_CODES:
            return JobAttemptState.failed
        return JobAttemptState.completed
    return JobAttemptState(result.state)


def _is_busy(exc: BaseException) -> bool:
    return isinstance(exc, DatabaseBusy) or (
        isinstance(exc, sqlite3.OperationalError)
        and ("locked" in str(exc).lower() or "busy" in str(exc).lower())
    )


def default_job_concurrency() -> int:
    """Return the process-wide number of worker slots used by the desktop worker.

    Slots only bound how many steps can be in flight; downloads have ``DOWNLOAD_SLOTS`` of their
    own on top. What actually runs together is decided per claim: CPU-heavy steps share
    ``cpu_job_budget`` and need free memory. ``FRAMEFLOW_JOB_CONCURRENCY`` is an escape hatch for machines with a
    known workload; invalid values fall back safely.
    """
    raw = os.environ.get("FRAMEFLOW_JOB_CONCURRENCY", "").strip()
    if raw:
        try:
            return max(1, min(8, int(raw)))
        except ValueError:
            pass
    logical = os.cpu_count() or 1
    memory_slots = max(1, int(psutil.virtual_memory().total // (2 * 1024**3)))
    return max(1, min(8, logical, memory_slots))


def cpu_job_budget(max_concurrency: int) -> int:
    """Up to five CPU-heavy jobs, as long as two threads each stay within two of the core count."""
    return max(1, min(max_concurrency, (physical_cores() + 2) // 2, 5))


def cpu_thread_share(cores: int, running: Sequence[int], coming: int) -> int:
    """Threads for a CPU-heavy step that starts now, beside steps already using ``running``.

    ``coming`` is how many more such steps can really start next to it (budget and memory). The
    free cores are split between them, rounded up so none stays idle; steps that started alone
    keep their large share, so a newcomer then gets an equal split instead. A session keeps its
    thread count for the whole step: one thread would leave the last step of a batch crawling on
    an idle machine, so the floor is two (one below four cores).
    """
    starting = coming + 1
    free = max(0, cores - sum(running))
    floor = 2 if cores >= 4 else 1
    return min(cores, max(floor, cores // (len(running) + starting), -(-free // starting)))


def _uses_ollama(conn: sqlite3.Connection, job: Job) -> bool:
    """Whether a translate job's provider is the local Ollama daemon (best effort)."""
    if job.kind != JobKind.translate or job.source_video_id is None:
        return False
    try:
        from frameflow.db.repositories.localization import get_effective_provider_config
        from frameflow.domain.localization import ProviderRole
        from frameflow.media.localization.provider_settings import OLLAMA_ADAPTER

        source = get_source_video(conn, job.source_video_id)
        settings = source.localization_settings if source else None
        if settings is None:
            return False
        provider = settings.translation_profile.provider
        config = get_effective_provider_config(conn, provider, ProviderRole.translation)
        return config is not None and config.adapter == OLLAMA_ADAPTER
    except Exception:  # noqa: BLE001 - admission must not fail on an odd settings row
        return False


def job_need(conn: sqlite3.Connection, job: Job) -> JobNeed:
    ram = _JOB_RAM_GIB.get(job.kind, _DEFAULT_RAM_GIB)
    if job.kind == JobKind.extract:
        try:
            inp = get_job_input(conn, job.id) or {}
            mode = inp.get("mode")
            if mode is None and job.source_video_id:
                config = get_extraction_config(conn, job.source_video_id)
                mode = config.mode if config else None
        except Exception:  # noqa: BLE001
            mode = None
        if mode in _ASR_MODES:
            ram = ASR_EXTRACT_RAM_GIB
    uses_ollama = _uses_ollama(conn, job)
    return JobNeed(max(ram, _DEFAULT_RAM_GIB) if uses_ollama else ram, uses_ollama)


class JobWorker:
    def __init__(
        self,
        db: Database,
        *,
        app_data_dir: Path,
        resolve_handler: Callable[[JobKind], JobHandler] = handlers.get_handler,
        clock: Clock | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        poll_interval_s: float = 0.5,
        max_concurrency: int = 1,
        cpu_budget: int | None = None,
    ) -> None:
        self.db = db
        self.app_data_dir = Path(app_data_dir)
        self.resolve_handler = resolve_handler
        self.clock = clock or db.clock
        self.monotonic = monotonic
        self.poll_interval_s = poll_interval_s
        self.max_concurrency = max(1, min(8, int(max_concurrency)))
        self.cpu_budget = max(1, int(cpu_budget)) if cpu_budget else cpu_job_budget(self.max_concurrency)
        self._current_lock = threading.Lock()
        self._claim_lock = threading.Lock()
        self._current: dict[str, tuple[str, str, CancelToken]] = {}
        self._owned: dict[str, Job] = {}
        self._claimed_at: dict[str, float] = {}
        self._needs: dict[str, JobNeed] = {}
        self._tasks: dict[str, TaskCompute] = {}
        self._threads: dict[str, int] = {}  # CPU threads given to each running CPU-heavy job
        # The job kept out by memory, and since when (anti-starvation).
        self._starving: tuple[str, float] | None = None
        # In memory only: a restart simply runs a waiting retry at once.
        self._not_before: dict[str, float] = {}  # "job_id:revision" -> monotonic time
        self._wake = threading.Event()
        self._stopping = False
        self._thread: threading.Thread | None = None
        self.healthy = True
        # Test seams: called after the claim commits / after the post-claim recheck.
        self._on_claimed: Callable[[Job, JobAttempt], None] | None = None
        self._on_published: Callable[[Job, JobAttempt], None] | None = None

    # -- control ---------------------------------------------------------------------------

    @property
    def current_job_id(self) -> str | None:
        with self._current_lock:
            return next(iter(self._owned), None)

    @property
    def current_job_ids(self) -> tuple[str, ...]:
        with self._current_lock:
            return tuple(self._owned)

    def request_cancel(self, job_id: str) -> None:
        """Cancel the running attempt's token if it belongs to ``job_id`` (no DB access)."""
        with self._current_lock:
            current = self._current.get(job_id)
            if current is not None:
                current[2].cancel()

    def wake(self) -> None:
        self._wake.set()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopping = False
        self._thread = threading.Thread(target=self._loop, name="frameflow-worker", daemon=True)
        self._thread.start()

    def stop(self, *, timeout_s: float = 10.0, cancel_running: bool = True) -> None:
        self._stopping = True
        if cancel_running:
            with self._current_lock:
                for _, _, token in self._current.values():
                    token.cancel()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout_s)
            # Keep the handle while a handler is still alive.  The sidecar must
            # retain its process lock until the worker has actually exited.
            if not self._thread.is_alive():
                self._thread = None

    def _lanes(self) -> list[Lane]:
        if self.max_concurrency == 1:
            return ["any"]
        lanes: list[Lane] = ["general"] * self.max_concurrency
        lanes.append("prep")
        lanes.extend(["download"] * DOWNLOAD_SLOTS)
        return lanes

    def _loop(self) -> None:
        threads = [
            threading.Thread(
                target=self._slot_loop, args=(lane,), name=f"frameflow-worker-{lane}-{i + 1}", daemon=True
            )
            for i, lane in enumerate(self._lanes())
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def _slot_loop(self, lane: Lane) -> None:
        while not self._stopping:
            try:
                worked = self._run_lane(lane)
                self.healthy = True
            except DatabaseBusy:
                # Another slot may be committing its claim.  Back off and let it finish.
                worked = False
            except Exception as exc:  # noqa: BLE001 - the worker must keep polling
                self.healthy = False
                log.error("Worker infrastructure error: %s", redact(repr(exc)))
                worked = False
            if not worked and not self._stopping:
                self._wake.wait(self.poll_interval_s)
                self._wake.clear()

    def run_until_idle(
        self, *, until: Callable[[], bool] | None = None, timeout_s: float | None = None
    ) -> None:
        """Run queued jobs until none is queued (or ``until`` holds). TimeoutError on timeout."""
        deadline = self.monotonic() + timeout_s if timeout_s is not None else None
        if self.max_concurrency > 1:
            started_here = self._thread is None or not self._thread.is_alive()
            if started_here:
                self.start()
            stopped_by_condition = False
            try:
                while True:
                    if until is not None and until():
                        stopped_by_condition = True
                        return
                    if deadline is not None and self.monotonic() >= deadline:
                        raise TimeoutError("The job queue did not become idle in time")
                    with self._claim_lock:
                        queued = self.db.connection().execute("SELECT 1 FROM jobs WHERE state='queued' LIMIT 1").fetchone()
                        if not queued and not self.current_job_ids:
                            return
                    time.sleep(min(.05, self.poll_interval_s))
            finally:
                if started_here:
                    self.stop(cancel_running=not stopped_by_condition)
        while True:
            if until is not None and until():
                return
            if deadline is not None and self.monotonic() >= deadline:
                raise TimeoutError("The job queue did not become idle in time")
            if self.run_once():
                continue
            # Nothing runnable now; an automatic retry waiting for its backoff is still work.
            wait = self._next_retry_wait()
            if wait is None:
                return
            time.sleep(min(self.poll_interval_s, wait))

    # -- one job ---------------------------------------------------------------------------

    def _clear(self, attempt_id: str) -> None:
        with self._current_lock:
            for job_id, current in list(self._current.items()):
                if current[1] == attempt_id:
                    del self._current[job_id]
                    self._owned.pop(job_id, None)
                    self._claimed_at.pop(job_id, None)
                    self._needs.pop(job_id, None)
                    self._tasks.pop(job_id, None)
                    self._threads.pop(job_id, None)
                    break
        self.wake()

    def _delayed_keys(self) -> tuple[str, ...]:
        """Retries still inside their backoff (expired entries are dropped)."""
        now = self.monotonic()
        with self._current_lock:
            for key in [k for k, t in self._not_before.items() if t <= now]:
                del self._not_before[key]
            return tuple(self._not_before)

    def _next_retry_wait(self) -> float | None:
        """Seconds until the earliest waiting retry of a still-queued job; None if there is none."""
        queued = queued_job_keys(self.db.connection())
        now = self.monotonic()
        with self._current_lock:
            for key in [k for k in self._not_before if k not in queued]:
                del self._not_before[key]  # cancelled, retried by the user, or already run
            waits = [t - now for t in self._not_before.values()]
        return max(0.0, min(waits)) if waits else None

    def _heavy_budget_full(self, owned: tuple[Job, ...]) -> bool:
        return sum(j.kind in CPU_HEAVY_KINDS for j in owned) >= self.cpu_budget

    def _warming(self, job: Job, now: float) -> bool:
        """Its models are not in memory yet, so available memory does not show its need."""
        task = self._tasks.get(job.id)
        if task is not None and task.models_loading > 0:
            return True  # loading, or waiting for its turn to load
        if task is not None and task.models_loaded:
            return False
        return now - self._claimed_at.get(job.id, now) < WARMUP_S

    def _free_gib(self, owned: tuple[Job, ...]) -> float:
        """Memory a new job may use: available minus the system reserve and warming jobs."""
        now = self.monotonic()
        with self._current_lock:
            warming = sum(
                self._needs[j.id].ram_gib
                if j.id in self._needs
                else _JOB_RAM_GIB.get(j.kind, _DEFAULT_RAM_GIB)
                for j in owned
                if self._warming(j, now)
            )
        return psutil.virtual_memory().available / 1024**3 - SYSTEM_RESERVE_GIB - warming

    def _starving_reserve(
        self, conn: sqlite3.Connection, head: Job | None, free: float, offline: tuple[str, ...]
    ) -> tuple[str | None, float]:
        """(id, RAM to keep free) of the job kept out by memory for ``STARVATION_S`` or longer.

        The wait belongs to one job until it is claimed or leaves the queue: another job that
        becomes the head (a new proxy, a download) does not restart the clock. Budgets play no
        part here; a job waiting for a CPU slot still needs its memory once the slot frees.
        """
        now = self.monotonic()
        if self._starving is not None:
            waiting = get_job(conn, self._starving[0])
            if waiting is None or waiting.state != JobState.queued or waiting.project_id in offline:
                self._starving = None
        if self._starving is None and head is not None and job_need(conn, head).ram_gib > max(0.0, free):
            self._starving = (head.id, now)
        if self._starving is None or now - self._starving[1] < STARVATION_S:
            return (self._starving[0] if self._starving else None), 0.0
        waiting = get_job(conn, self._starving[0])
        return self._starving[0], job_need(conn, waiting).ram_gib if waiting else 0.0

    def _query(
        self,
        conn: sqlite3.Connection,
        owned: tuple[Job, ...],
        offline: tuple[str, ...],
        excluded: set[str],
        limit: int,
        *,
        also_blocked: tuple[str, ...] = (),
    ) -> list[Job]:
        return next_queued_jobs(
            conn,
            blocked_sources=(*(j.source_video_id for j in owned if j.source_video_id), *also_blocked),
            allow_maintenance=not owned,
            blocked_projects=offline,
            excluded_kinds=tuple(sorted(excluded)),
            delayed=self._delayed_keys(),
            limit=limit,
        )

    def _pick_for(
        self, lane: Lane, conn: sqlite3.Connection, owned: tuple[Job, ...], offline: tuple[str, ...]
    ) -> tuple[Job, JobNeed] | None:
        if lane == "download":
            return self._pick_download(conn, owned, offline)
        if lane == "prep":
            return self._pick_prep(conn, owned, offline)
        return self._pick(conn, owned, offline)

    def _pick_download(
        self, conn: sqlite3.Connection, owned: tuple[Job, ...], offline: tuple[str, ...]
    ) -> tuple[Job, JobNeed] | None:
        """The next download. Only the download cap counts: it needs the network, not CPU or RAM."""
        if sum(j.kind in DOWNLOAD_KINDS for j in owned) >= DOWNLOAD_SLOTS:
            return None
        found = self._query(conn, owned, offline, _all_kinds_except(DOWNLOAD_KINDS), 1)
        return (found[0], job_need(conn, found[0])) if found else None

    def _pick_prep(
        self, conn: sqlite3.Connection, owned: tuple[Job, ...], offline: tuple[str, ...]
    ) -> tuple[Job, JobNeed] | None:
        """One proxy beside long steps that fill the CPU budget, the slots or the memory.

        At most one proxy runs this way, so it adds at most 0.25 GiB and one encode. A big job
        waiting for memory is not held up: as soon as it could really start, a proxy that would
        take that memory waits, and no chain of overlapping proxies can keep the memory taken.
        """
        others = tuple(j for j in owned if j.kind not in DOWNLOAD_KINDS)
        if not others or any(j.kind in PREP_KINDS for j in others):
            return None
        found = self._query(conn, owned, offline, _all_kinds_except(PREP_KINDS), 1)
        if not found:
            return None
        need = job_need(conn, found[0])
        free = self._free_gib(owned)
        if need.ram_gib > free + SYSTEM_RESERVE_GIB - PREP_RESERVE_GIB:
            return None
        starving_id, reserve = self._starving_reserve(conn, None, free, offline)
        can_start = len(others) < self.max_concurrency and not self._heavy_budget_full(owned)
        if found[0].id != starving_id and can_start and reserve <= free < reserve + need.ram_gib:
            return None
        return found[0], need

    def _pick(
        self, conn: sqlite3.Connection, owned: tuple[Job, ...], offline: tuple[str, ...]
    ) -> tuple[Job, JobNeed] | None:
        """The first queued job, in priority order, that fits the budgets and free memory.

        With nothing but downloads running one job always makes progress. Otherwise the scan looks
        past a head that does not fit (head-of-line blocking left ten videos waiting behind two
        OCR jobs). Kinds whose budget or smallest memory need cannot fit are left out of the
        query, so the scan window is never filled by jobs that cannot start.
        """
        if self.max_concurrency == 1:
            first = self._query(conn, owned, offline, set(), 1)
            return (first[0], job_need(conn, first[0])) if first else None
        # Either the general or prep lane can claim the first proxy. Both must respect the
        # same cap so free general slots cannot claim additional proxies beside it.
        other_lane = {str(k) for k in DOWNLOAD_KINDS}
        if any(j.kind in PREP_KINDS for j in owned):
            other_lane.update(str(k) for k in PREP_KINDS)
        head = next(iter(self._query(conn, owned, offline, other_lane, 1)), None)
        if head is None:
            return None
        if all(j.kind in DOWNLOAD_KINDS for j in owned):
            return head, job_need(conn, head)
        free = self._free_gib(owned)
        starving_id, reserve = self._starving_reserve(conn, head, free, offline)
        excluded = other_lane | {
            str(kind)
            for kind in JobKind
            if (ram := _JOB_RAM_GIB.get(kind, _DEFAULT_RAM_GIB)) > 0 and ram > free
        }
        if self._heavy_budget_full(owned):
            excluded.update(str(k) for k in CPU_HEAVY_KINDS)
        candidates = self._query(conn, owned, offline, excluded, CANDIDATE_SCAN)
        with self._current_lock:
            ollama_running = sum(
                1 for j in owned if j.id in self._needs and self._needs[j.id].uses_ollama
            )
        for job in candidates:
            need = job_need(conn, job)
            if need.uses_ollama and ollama_running >= OLLAMA_TRANSLATE_SLOTS:
                continue
            # Only admit work that still leaves a starved job's memory free.
            kept = 0.0 if job.id == starving_id else reserve
            if need.ram_gib == 0 or need.ram_gib + kept <= free:
                return job, need
        return None

    def _coming_beside(
        self,
        conn: sqlite3.Connection,
        job: Job,
        need: JobNeed,
        owned: tuple[Job, ...],
        offline: tuple[str, ...],
    ) -> int:
        """How many waiting CPU-heavy steps can start next to ``job``: budget and memory both."""
        room = self.cpu_budget - 1 - sum(j.kind in CPU_HEAVY_KINDS for j in owned)
        if room <= 0:
            return 0
        free = self._free_gib(owned) - need.ram_gib
        videos = {job.source_video_id} if job.source_video_id else set()
        proxy_claimed = job.kind in PREP_KINDS or any(j.kind in PREP_KINDS for j in owned)
        excluded = _all_kinds_except(CPU_HEAVY_KINDS)
        if proxy_claimed:
            excluded.update(str(k) for k in PREP_KINDS)
        coming = 0
        for other in self._query(
            conn, owned, offline, excluded, CANDIDATE_SCAN,
            also_blocked=tuple(videos),
        ):
            if other.id == job.id or (other.source_video_id and other.source_video_id in videos):
                continue  # one running step per video
            if proxy_claimed and other.kind in PREP_KINDS:
                continue
            ram = job_need(conn, other).ram_gib
            if ram > free:
                continue
            free -= ram
            coming += 1
            proxy_claimed |= other.kind in PREP_KINDS
            if other.source_video_id:
                videos.add(other.source_video_id)
            if coming >= room:
                break
        return coming

    def _cpu_threads(
        self,
        conn: sqlite3.Connection,
        job: Job,
        need: JobNeed,
        owned: tuple[Job, ...],
        offline: tuple[str, ...],
    ) -> int | None:
        """This job's share of the cores, sized by the CPU-heavy steps that really run beside it.

        A lone step gets every core even with a long queue that memory keeps waiting. A step that
        joins later can briefly oversubscribe the cores: sessions keep the share they started with.
        """
        if job.kind not in CPU_HEAVY_KINDS:
            return None
        cores = physical_cores()
        if self.max_concurrency == 1:
            return cores
        with self._current_lock:
            running = [self._threads.get(j.id, 1) for j in owned if j.kind in CPU_HEAVY_KINDS]
        return cpu_thread_share(cores, running, self._coming_beside(conn, job, need, owned, offline))

    def run_once(self) -> bool:
        """Claim and run the first queued job that fits; False when none can start now."""
        if self.max_concurrency == 1:
            return self._run_lane("any")
        return self._run_lane("general") or self._run_lane("prep") or self._run_lane("download")

    def _run_lane(self, lane: Lane) -> bool:
        kinds = _LANE_KINDS.get(lane)
        if kinds is not None and not count_queued_jobs(self.db.connection(), kinds):
            return False  # idle lanes poll with one read, without taking the write lock
        try:
            with self._claim_lock:
                with self._current_lock:
                    owned = tuple(self._owned.values())
                if any(j.kind in MAINTENANCE_KINDS for j in owned):
                    return False
                with self.db.transaction() as tx:
                    # Jobs of a project whose folder is missing or moving wait, untouched.
                    offline = tuple(sorted(unavailable_project_ids(tx.conn)))
                    picked = self._pick_for(lane, tx.conn, owned, offline)
                    if picked is None:
                        return False
                    queued, need = picked
                    cpu_threads = self._cpu_threads(tx.conn, queued, need, owned, offline)
                    job, attempt = start_attempt(tx, queued.id)
                    refresh_source_batch(tx, job.source_video_id)
                with self._current_lock:
                    self._owned[job.id] = job
                    self._claimed_at[job.id] = self.monotonic()
                    self._needs[job.id] = need
                    if cpu_threads is not None:
                        self._threads[job.id] = cpu_threads
                    if self._starving is not None and self._starving[0] == job.id:
                        self._starving = None
        except (InvalidStateTransition, DatabaseBusy):
            log.warning("Job claim was rejected; polling again")
            return False
        if self._on_claimed is not None:
            try:
                self._on_claimed(job, attempt)
            except BaseException:
                self._clear(attempt.id)
                raise
        token = CancelToken()
        with self._current_lock:
            self._current[job.id] = (job.id, attempt.id, token)
            # stop() may have won the claim/publication race while no current
            # token was visible. Publish the cancellation under the same lock
            # so a stopping worker never starts a fresh handler.
            if self._stopping:
                token.cancel()
        try:
            return self._dispatch(job, attempt, token, cpu_threads=cpu_threads)
        finally:
            self._clear(attempt.id)

    def _dispatch(
        self, job: Job, attempt: JobAttempt, token: CancelToken, *, cpu_threads: int | None = None
    ) -> bool:
        # A cancel committed between the claim and the token publication is seen here.
        with self.db.read() as conn:
            current = get_job(conn, job.id)
            if (
                current is None
                or current.state != JobState.running
                or current.active_attempt_id != attempt.id
            ):
                token.cancel()
            project = get_project(conn, job.project_id) if job.project_id else None
        if token.is_cancelled():
            return True
        if self._on_published is not None:
            self._on_published(job, attempt)
        root = Path(project.root_path) if project is not None else self.app_data_dir
        try:
            work_dir = resolve_project_path(root, attempt.work_path)
            work_dir.mkdir(parents=True, exist_ok=False)
        except (OSError, FrameFlowError) as exc:
            code = exc.code if isinstance(exc, FrameFlowError) else ErrorCode.INTERNAL_ERROR
            log.error("Attempt directory unavailable: %s", redact(repr(exc)))
            self.apply_result(
                job.id,
                attempt.id,
                HandlerResult("failed", code, "The attempt work directory is unavailable", None),
            )
            return True
        ctx = WorkerJobContext(
            db=self.db,
            job=job,
            attempt=attempt,
            project_root=root,
            work_dir=work_dir,
            cancel=token,
            app_data_dir=self.app_data_dir,
            clock=self.clock,
            monotonic=self.monotonic,
        )
        try:
            handler = self.resolve_handler(JobKind(job.kind))
        except LookupError:
            result = HandlerResult(
                "failed", ErrorCode.INTERNAL_ERROR, f"No handler for {job.kind}", None
            )
        else:
            with (
                task_compute_scope(
                    isolated=self.max_concurrency > 1, cpu_threads=cpu_threads, cancel=token
                ) as task,
                video_log_scope(ctx),
                job_resource_scope(ctx),
            ):
                with self._current_lock:
                    self._tasks[job.id] = task  # model-loading signals for memory admission
                result = run_handler(handler, ctx)
                level = logging.ERROR if result.state == "failed" else logging.WARNING if result.error_code else logging.INFO
                log.log(level, "Step result: %s%s", result.state, f" · {result.error_code}: {result.error_detail or ''}" if result.error_code else "")
        if self._stopping:
            # Leave the job running; the next startup's recovery requeues it.
            return True
        retry_message = self.apply_result(job.id, attempt.id, result)
        if retry_message:
            # After the step's own log scope: shown in the video's log as the next line.
            write_video_log(ctx, logging.WARNING, retry_message)
        return True

    # -- outcome ---------------------------------------------------------------------------

    def apply_result(self, job_id: str, attempt_id: str, result: HandlerResult) -> str | None:
        """Persist one outcome; DB contention retries this same operation only.

        Returns the message of an automatic retry it scheduled, if any.
        """
        delay = 0.05
        for i in range(APPLY_RETRIES):
            try:
                return self._apply(job_id, attempt_id, result)
            except Exception as exc:
                if not _is_busy(exc) or i == APPLY_RETRIES - 1:
                    log.error(
                        "Job outcome could not be persisted; startup recovery will handle it: %s",
                        redact(repr(exc)),
                    )
                    if not _is_busy(exc):
                        raise
                    return None
                time.sleep(delay)
                delay *= 2
        return None

    def _apply(self, job_id: str, attempt_id: str, result: HandlerResult) -> str | None:
        scheduled: str | None = None
        try:
            with self.db.transaction() as tx:
                job = get_job(tx.conn, job_id)
                if job is None or job.state != JobState.running or job.active_attempt_id != attempt_id:
                    return None  # cancel (or another decision) already won
                if list_unresolved_provider_requests(tx.conn, job_id=job_id):
                    result = HandlerResult(
                        "waiting_review",
                        ErrorCode.PROVIDER_OUTCOME_UNKNOWN,
                        "The provider may already have processed (and charged for) this request",
                        None,
                    )
                    allow_retry = False
                else:
                    allow_retry = True
                code = str(result.error_code) if result.error_code is not None else None
                detail = result.error_detail
                if allow_retry and result.state == "failed":
                    ended = [
                        a.model_copy(update={"state": JobAttemptState.failed, "error_code": code})
                        if a.id == attempt_id
                        else a
                        for a in list_job_attempts(tx.conn, job_id)
                    ]
                    retries = automatic_retries_exhausted(
                        ended, max_attempts=job.max_attempts, after_attempt=user_retry_boundary(job_id)
                    )
                    if retries:
                        detail = exhausted_detail(detail, retries)
                updated = transition_job(
                    tx,
                    job_id,
                    JobState(result.state),
                    attempt_state=attempt_state_for(result),
                    step=result.state,
                    error_code=code,
                    error_detail=redact(detail) if detail else None,
                    output_artifact_id=result.output_artifact_id,
                    message=result.state.replace("_", " ").capitalize(),
                )
                plan = (
                    retry_plan_for_history(
                        list_job_attempts(tx.conn, job_id),
                        max_attempts=updated.max_attempts,
                        after_attempt=user_retry_boundary(job_id),
                    )
                    if allow_retry and updated.state == JobState.failed
                    else None
                )
                if plan is not None:
                    retried = retry_job(
                        tx,
                        job_id,
                        acknowledge_possible_charge=False,
                        message=plan.message,
                        automatic=True,
                    )
                    if updated.kind in DOWNLOAD_KINDS and updated.source_video_id:
                        # Waiting for the retry is not a failed video: the card shows it queued.
                        mark_sources_status(
                            tx,
                            from_status=SourceStatus.failed,
                            to_status=SourceStatus.queued,
                            error_code=None,
                            source_ids=[updated.source_video_id],
                        )
                    if plan.delay_s > 0:
                        # Registered before the commit makes the job claimable by another slot.
                        scheduled = f"{retried.id}:{retried.revision}"
                        with self._current_lock:
                            self._not_before[scheduled] = self.monotonic() + plan.delay_s
                    log.warning("%s", plan.message)
                refresh_source_batch(tx, updated.source_video_id)
        except BaseException:
            if scheduled is not None:
                with self._current_lock:
                    self._not_before.pop(scheduled, None)
            raise
        return plan.message if plan is not None and plan.delay_s > 0 else None
