from __future__ import annotations

import json
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from frameflow.config import recap_enabled
from frameflow.db.connection import Database
from frameflow.db.repositories.recap import claim_next_recap_job, record_recap_attempt
from frameflow.domain.enums import RecapJobAttemptStatus
from frameflow.domain.recap import RecapJob, RecapJobAttempt
from frameflow.domain.types import new_id
from frameflow.jobs.handlers import CancelToken, JobCancelled
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
from frameflow.services.recap.jobs import revision

from .recap_handlers import RecapHandlerOutcome, UnknownProviderOutcome, default_handlers

if TYPE_CHECKING:
    from frameflow.api.context import AppContext


@dataclass
class RecapContext:
    db: Database
    job: RecapJob
    cancel: CancelToken
    app: AppContext | None
    work_dir: Path
    _recap_video_duration_ms: int | None = field(default=None, init=False)
    _recap_container_duration_ms: int | None = field(default=None, init=False)

    @property
    def checkpoint_artifact_id(self) -> str | None:
        return self.job.checkpoint_artifact_id

    def run_subprocess(
        self,
        argv: list[str],
        *,
        timeout_s: float | None = None,
        env: dict[str, str] | None = None,
        cwd: Path | None = None,
        **kwargs: Any,
    ) -> subprocess.CompletedProcess[bytes]:
        if env is not None:
            kwargs["env"] = env
        return run_cancellable_subprocess(
            argv, cancel=self.cancel, cwd=cwd or self.work_dir, timeout_s=timeout_s, **kwargs
        )


@dataclass
class RecapWorker:
    db: Database
    clock: object | None = None
    handlers: dict[str, Callable[[RecapContext], Any]] = field(default_factory=default_handlers)
    publisher: object | None = None
    app: AppContext | None = None
    work_dir: Path | None = None
    lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    cancel_tokens: dict[str, CancelToken] = field(default_factory=dict, init=False)
    stopping: threading.Event = field(default_factory=threading.Event, init=False)

    def run_once(self) -> bool:
        if self.stopping.is_set() or (self.app and not recap_enabled(self.app.settings)):
            return False
        if not self.lock.acquire(False):
            return False
        try:
            # A retry must never observe a claimed job without its running attempt.
            with self.db.transaction() as tx:
                from frameflow.services.project_folder import unavailable_project_ids

                job = claim_next_recap_job(
                    tx, blocked_projects=tuple(sorted(unavailable_project_ids(tx.conn)))
                )
                if job is None:
                    return False
                number = tx.conn.execute(
                    "SELECT COALESCE(MAX(attempt_number),0)+1 FROM recap_job_attempts WHERE job_id=?",
                    (job.id,),
                ).fetchone()[0]
                attempt = RecapJobAttempt(
                    id=new_id(),
                    job_id=job.id,
                    attempt_number=number,
                    started_at=tx.now_iso,
                    status=RecapJobAttemptStatus.running,
                )
                record_recap_attempt(tx, job.project_id, job.recap_project_id, attempt)
            token = CancelToken()
            self.cancel_tokens[job.id] = token
            try:
                self._execute(job, attempt, token)
            finally:
                self.cancel_tokens.pop(job.id, None)
            return True
        finally:
            self.lock.release()

    def _execute(self, job: RecapJob, attempt: RecapJobAttempt, token: CancelToken) -> None:
        try:
            conn = self.db.connection()
            current = conn.execute("SELECT status FROM recap_jobs WHERE id=?", (job.id,)).fetchone()
            if not current or current[0] != "running" or self.stopping.is_set():
                raise JobCancelled()
            token.raise_if_cancelled()
            if not self._revision_matches(conn, job):
                raise StaleRevision()
            if self.work_dir:
                self.work_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix="recap-", dir=self.work_dir) as tmp:
                ctx = RecapContext(self.db, job, token, self.app, Path(tmp))
                result = self.handlers[job.stage](ctx)
                if not isinstance(result, RecapHandlerOutcome):
                    raise TypeError("Invalid recap handler outcome")
                self._finish(job, attempt, token, result)
                return
        except UnknownProviderOutcome:
            result = RecapHandlerOutcome("needs_review", error_code="unknown_provider_outcome")
        except JobCancelled:
            result = RecapHandlerOutcome("cancelled")
        except StaleRevision:
            result = RecapHandlerOutcome("failed", error_code="stale_revision")
        except Exception as exc:  # noqa: BLE001
            # Avoid storing provider URLs or command lines with secrets.
            result = RecapHandlerOutcome("failed", error_code=type(exc).__name__)
        self._finish(job, attempt, token, result)

    def _finish(
        self,
        job: RecapJob,
        attempt: RecapJobAttempt,
        token: CancelToken,
        result: RecapHandlerOutcome,
    ) -> None:
        with self.db.transaction() as tx:
            current = tx.conn.execute(
                "SELECT status FROM recap_jobs WHERE id=?", (job.id,)
            ).fetchone()
            if not current or current[0] not in ("running", "paused", "cancelled"):
                return
            status = result.state
            if current[0] != "running":
                status = current[0]
            elif token.is_cancelled():
                status = "cancelled"
            elif status in ("completed", "needs_review"):
                if not self._revision_matches(tx.conn, job):
                    raise StaleRevision()
                if result.publish:
                    result.publish(tx)
            elif status not in ("needs_review", "cancelled"):
                status = "failed"

            checkpoint = result.checkpoint if status == "completed" else None
            artifact_id = (checkpoint or {}).get("artifact_id")
            if (
                artifact_id
                and not tx.conn.execute(
                    """SELECT 1 FROM recap_artifacts WHERE id=? AND project_id=?
                AND recap_project_id=? AND item_id IS ? AND status='ready'""",
                    (artifact_id, job.project_id, job.recap_project_id, job.item_id),
                ).fetchone()
            ):
                raise ValueError("Missing committed checkpoint")
            tx.conn.execute(
                "UPDATE recap_jobs SET status=?, checkpoint_artifact_id=COALESCE(?,checkpoint_artifact_id) WHERE id=?",
                (status, artifact_id, job.id),
            )
            # Pausing stops this attempt. Review is a job decision on an unsuccessful attempt.
            attempt_status = {"paused": "cancelled", "needs_review": "failed"}.get(status, status)
            tx.conn.execute(
                """UPDATE recap_job_attempts SET status=?,provider_request_id=?,result_state_json=?,
                finished_at=?,error_code=? WHERE id=? AND status='running'""",
                (
                    attempt_status,
                    result.provider_request_id,
                    json.dumps({"checkpoint": checkpoint, "state": status}),
                    tx.now_iso,
                    result.error_code if attempt_status == "failed" else None,
                    attempt.id,
                ),
            )

    @staticmethod
    def _revision_matches(conn: Any, job: RecapJob) -> bool:
        current = revision(conn, job.recap_project_id, job.item_id)
        # Enqueueing an assemble job bumps its project revision. The captured
        # input revision remains the revision observed at enqueue time.
        return current == job.input_revision + int(job.item_id is None)

    def cancel(self, jid: str) -> None:
        token = self.cancel_tokens.get(jid)
        if token:
            token.cancel()

    def stop(self) -> None:
        self.stopping.set()
        for token in tuple(self.cancel_tokens.values()):
            token.cancel()


class StaleRevision(Exception):
    pass
