"""A real JobContext for handler tests: real DB, real attempt directory, real subprocess."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from frameflow.db.connection import Database
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.projects import get_project
from frameflow.domain.job import Job, JobAttempt
from frameflow.jobs.handlers import CancelToken
from frameflow.jobs.service import start_attempt
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess


@dataclass
class FakeJobContext:
    db: Database
    job: Job
    attempt: JobAttempt
    project_root: Path
    app_data_dir: Path
    work_dir: Path
    cancel: CancelToken = field(default_factory=CancelToken)
    progress_calls: list[tuple[float, str]] = field(default_factory=list)
    subprocess_calls: list[list[str]] = field(default_factory=list)
    before_subprocess: Callable[[list[str]], None] | None = None

    @classmethod
    def start(cls, db: Database, job_id: str, *, app_data_dir: Path) -> FakeJobContext:
        current = get_job(db.connection(), job_id)
        if current is None or current.state != "queued":
            raise ValueError("FakeJobContext.start requires a queued job")
        with db.transaction() as tx:
            job, attempt = start_attempt(tx, job_id)
        if job.project_id is not None:
            project = get_project(db.connection(), job.project_id)
            assert project is not None
            root = Path(project.root_path)
        else:
            root = Path(app_data_dir)
        work_dir = root.joinpath(*attempt.work_path.split("/"))
        work_dir.mkdir(parents=True, exist_ok=False)
        return cls(
            db=db,
            job=job,
            attempt=attempt,
            project_root=root,
            app_data_dir=Path(app_data_dir),
            work_dir=work_dir,
        )

    def progress(self, fraction: float, message: str) -> None:
        if not 0.0 <= fraction <= 1.0:
            raise ValueError("progress fraction must be within [0, 1]")
        self.progress_calls.append((fraction, message))

    def run_subprocess(
        self,
        argv: list[str],
        *,
        timeout_s: float | None = None,
        env: dict[str, str] | None = None,
        on_output_line: Callable[[str], None] | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        self.subprocess_calls.append(list(argv))
        if self.before_subprocess is not None:
            self.before_subprocess(argv)
        return run_cancellable_subprocess(
            argv, cancel=self.cancel, timeout_s=timeout_s, env=env, on_output_line=on_output_line
        )
