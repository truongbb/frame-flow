"""The worker's concrete JobContext (R4)."""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from frameflow.db.connection import Database
from frameflow.domain.job import Job, JobAttempt
from frameflow.domain.time import Clock
from frameflow.errors import DatabaseBusy, InvalidStateTransition, NotFound
from frameflow.jobs.handlers import CancelToken
from frameflow.jobs.service import checkpoint_job
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess

log = logging.getLogger(__name__)

PROGRESS_INTERVAL_S = 1.0


@dataclass
class WorkerJobContext:
    db: Database
    job: Job
    attempt: JobAttempt
    project_root: Path
    work_dir: Path
    cancel: CancelToken
    app_data_dir: Path
    clock: Clock
    monotonic: Callable[[], float] = field(default=lambda: 0.0)
    _last_progress: float | None = field(default=None, init=False, repr=False)

    def progress(self, fraction: float, message: str) -> None:
        """Persist a checkpoint at most once per second; ValueError outside [0, 1]."""
        if not 0.0 <= fraction <= 1.0:
            raise ValueError("progress fraction must be within [0, 1]")
        now = self.monotonic()
        if self._last_progress is not None and now - self._last_progress < PROGRESS_INTERVAL_S:
            return
        self._last_progress = now
        try:
            with self.db.transaction() as tx:
                checkpoint_job(
                    tx, self.job.id, step=message or "running", progress=fraction, message=message
                )
        except (InvalidStateTransition, NotFound):
            # The job left running (user cancel won); stop the handler at its next check.
            self.cancel.cancel()
        except DatabaseBusy:
            log.warning("Progress checkpoint skipped: database busy")

    def run_subprocess(
        self,
        argv: list[str],
        *,
        timeout_s: float | None = None,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        return run_cancellable_subprocess(
            argv, cancel=self.cancel, timeout_s=timeout_s, env=env, cwd=self.work_dir
        )
