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
from collections.abc import Callable
from pathlib import Path

import psutil

from frameflow.db.connection import Database
from frameflow.db.repositories.jobs import get_job, next_queued_job
from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.provider_requests import list_unresolved_provider_requests
from frameflow.domain.enums import JobAttemptState, JobKind, JobState
from frameflow.domain.job import Job, JobAttempt
from frameflow.domain.time import Clock
from frameflow.errors import DatabaseBusy, ErrorCode, FrameFlowError, InvalidStateTransition
from frameflow.jobs import handlers
from frameflow.jobs.batch_status import refresh_source_batch
from frameflow.jobs.context import WorkerJobContext
from frameflow.jobs.handlers import CancelToken, HandlerResult, JobHandler, run_handler
from frameflow.jobs.policy import AUTO_RETRY_CODES
from frameflow.jobs.service import retry_job, start_attempt, transition_job
from frameflow.jobs.video_logs import video_log_scope
from frameflow.logging.redaction import redact
from frameflow.media.compute import task_compute_scope
from frameflow.media.local_resources import job_resource_scope
from frameflow.security.paths import resolve_project_path
from frameflow.services.project_folder import unavailable_project_ids

log = logging.getLogger(__name__)

_FAILED_ATTEMPT_CODES = frozenset(
    {ErrorCode.SPEND_CAP_REACHED, ErrorCode.SPEND_PRICE_UNKNOWN, ErrorCode.SPEND_LIMIT_UNSET}
)
APPLY_RETRIES = 5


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
    """Return the conservative process-wide parallelism used by the desktop worker.

    The queue is deliberately small enough to leave CPU/RAM for the UI.  ``FRAMEFLOW_JOB_CONCURRENCY``
    is an escape hatch for machines with a known workload; invalid values fall back safely.
    """
    raw = os.environ.get("FRAMEFLOW_JOB_CONCURRENCY", "").strip()
    if raw:
        try:
            return max(1, min(8, int(raw)))
        except ValueError:
            pass
    logical = os.cpu_count() or 1
    memory_slots = max(1, int(psutil.virtual_memory().total // (4 * 1024**3)))
    return max(1, min(4, logical // 2, memory_slots))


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
    ) -> None:
        self.db = db
        self.app_data_dir = Path(app_data_dir)
        self.resolve_handler = resolve_handler
        self.clock = clock or db.clock
        self.monotonic = monotonic
        self.poll_interval_s = poll_interval_s
        self.max_concurrency = max(1, min(8, int(max_concurrency)))
        self._current_lock = threading.Lock()
        self._claim_lock = threading.Lock()
        self._current: dict[str, tuple[str, str, CancelToken]] = {}
        self._owned: dict[str, Job] = {}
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

    def _loop(self) -> None:
        threads = [
            threading.Thread(target=self._slot_loop, name=f"frameflow-worker-{i + 1}", daemon=True)
            for i in range(self.max_concurrency)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def _slot_loop(self) -> None:
        while not self._stopping:
            try:
                worked = self.run_once()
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
            if not self.run_once():
                return

    # -- one job ---------------------------------------------------------------------------

    def _clear(self, attempt_id: str) -> None:
        with self._current_lock:
            for job_id, current in list(self._current.items()):
                if current[1] == attempt_id:
                    del self._current[job_id]
                    self._owned.pop(job_id, None)
                    break
        self.wake()

    def _has_capacity(self, job: Job) -> bool:
        """Let one job make progress; admit overflow only with RAM and CPU headroom."""
        if self.max_concurrency == 1 or not self.current_job_ids:
            return True
        minimum = {"tts": 2, "separate": 2, "extract": 1, "render": .5, "preview_render": .5}.get(job.kind, .25)
        return psutil.virtual_memory().available >= (2 + minimum) * 1024**3 and psutil.cpu_percent() < 90

    def run_once(self) -> bool:
        """Run the head of the queue; False when nothing is queued."""
        try:
            with self._claim_lock:
                with self._current_lock:
                    owned = tuple(self._owned.values())
                if any(j.kind in {"cleanup", "model_install", "tool_update"} for j in owned):
                    return False
                blocked = tuple(j.source_video_id for j in owned if j.source_video_id)
                with self.db.transaction() as tx:
                    # Jobs of a project whose folder is missing or moving wait, untouched.
                    offline = tuple(sorted(unavailable_project_ids(tx.conn)))
                    queued = next_queued_job(
                        tx.conn,
                        blocked_sources=blocked,
                        allow_maintenance=not owned,
                        blocked_projects=offline,
                    )
                    if queued is None or not self._has_capacity(queued):
                        return False
                    job, attempt = start_attempt(tx, queued.id)
                    refresh_source_batch(tx, job.source_video_id)
                with self._current_lock:
                    self._owned[job.id] = job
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
            return self._dispatch(job, attempt, token)
        finally:
            self._clear(attempt.id)

    def _dispatch(self, job: Job, attempt: JobAttempt, token: CancelToken) -> bool:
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
            with task_compute_scope(isolated=self.max_concurrency > 1), video_log_scope(ctx), job_resource_scope(ctx):
                result = run_handler(handler, ctx)
                level = logging.ERROR if result.state == "failed" else logging.WARNING if result.error_code else logging.INFO
                log.log(level, "Step result: %s%s", result.state, f" · {result.error_code}: {result.error_detail or ''}" if result.error_code else "")
        if self._stopping:
            # Leave the job running; the next startup's recovery requeues it.
            return True
        self.apply_result(job.id, attempt.id, result)
        return True

    # -- outcome ---------------------------------------------------------------------------

    def apply_result(self, job_id: str, attempt_id: str, result: HandlerResult) -> None:
        """Persist one outcome; DB contention retries this same operation only."""
        delay = 0.05
        for i in range(APPLY_RETRIES):
            try:
                self._apply(job_id, attempt_id, result)
                return
            except Exception as exc:
                if not _is_busy(exc) or i == APPLY_RETRIES - 1:
                    log.error(
                        "Job outcome could not be persisted; startup recovery will handle it: %s",
                        redact(repr(exc)),
                    )
                    if not _is_busy(exc):
                        raise
                    return
                time.sleep(delay)
                delay *= 2

    def _apply(self, job_id: str, attempt_id: str, result: HandlerResult) -> None:
        with self.db.transaction() as tx:
            job = get_job(tx.conn, job_id)
            if job is None or job.state != JobState.running or job.active_attempt_id != attempt_id:
                return  # cancel (or another decision) already won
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
            updated = transition_job(
                tx,
                job_id,
                JobState(result.state),
                attempt_state=attempt_state_for(result),
                step=result.state,
                error_code=code,
                error_detail=redact(result.error_detail) if result.error_detail else None,
                output_artifact_id=result.output_artifact_id,
                message=result.state.replace("_", " ").capitalize(),
            )
            if (
                allow_retry
                and updated.state == JobState.failed
                and result.error_code in AUTO_RETRY_CODES
                and updated.attempts < updated.max_attempts
            ):
                retry_job(tx, job_id, acknowledge_possible_charge=False)
            refresh_source_batch(tx, updated.source_video_id)
