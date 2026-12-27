"""The worker's concrete JobContext (R4)."""

from __future__ import annotations

import logging
import re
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
    last_work_fraction: float = field(default=0.0, init=False)
    _step: str | None = field(default=None, init=False, repr=False)

    def progress(self, fraction: float, message: str) -> None:
        """Persist a checkpoint at most once per second, and always when another step begins.

        ValueError outside [0, 1].
        """
        if not 0.0 <= fraction <= 1.0:
            raise ValueError("progress fraction must be within [0, 1]")
        now = self.monotonic()
        # Counters such as "3 / 120 segments" are the same step.
        step = re.sub(r"\d+", "", message)
        if not message.startswith("Initializing"):
            self.last_work_fraction = fraction
        if (
            step == self._step
            and self._last_progress is not None
            and now - self._last_progress < PROGRESS_INTERVAL_S
        ):
            return
        self._step = step
        self._last_progress = now
        logging.getLogger("frameflow.jobs.progress").info("%s · %.0f%%", message, fraction * 100)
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
        on_output_line: Callable[[str], None] | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        return run_cancellable_subprocess(
            argv,
            cancel=self.cancel,
            timeout_s=timeout_s,
            env=env,
            cwd=self.work_dir,
            on_output_line=on_output_line,
        )
