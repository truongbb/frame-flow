"""Job handler contract shared by every milestone that runs work in the worker.

A handler does the work for one job attempt, promotes its own result behind the
attempt fence and returns a ``HandlerOutcome``. It never changes ``Job.state``;
the worker (M5) applies the outcome. ``run_handler`` maps exceptions to results.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from frameflow.db.connection import Database
from frameflow.domain.enums import JobKind
from frameflow.domain.job import Job, JobAttempt
from frameflow.errors import ErrorCode, FrameFlowError
from frameflow.logging.redaction import redact

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

log = logging.getLogger(__name__)


class JobCancelled(Exception):
    """Raised inside a handler when its cancellation token has been set."""


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise JobCancelled()

    def wait(self, timeout_s: float) -> bool:
        return self._event.wait(timeout_s)


@dataclass(frozen=True)
class HandlerOutcome:
    state: Literal["completed", "waiting_review", "failed"]
    error_code: ErrorCode | None = None
    output_artifact_id: str | None = None
    error_detail: str | None = None

    def __post_init__(self) -> None:
        if self.state not in ("completed", "waiting_review", "failed"):
            raise ValueError("Invalid handler outcome state")
        if self.state == "completed" and self.error_code is not None:
            raise ValueError("Completed outcomes carry no error code")
        if self.state != "completed" and self.error_code is None:
            raise ValueError("Failed and waiting_review outcomes require an error code")


class JobContext(Protocol):
    db: Database
    job: Job
    attempt: JobAttempt
    project_root: Path
    app_data_dir: Path
    work_dir: Path
    cancel: CancelToken

    def progress(self, fraction: float, message: str) -> None: ...

    def run_subprocess(
        self,
        argv: list[str],
        *,
        timeout_s: float | None = None,
        env: dict[str, str] | None = None,
        on_output_line: Callable[[str], None] | None = None,
    ) -> subprocess.CompletedProcess[bytes]: ...


JobHandler = Callable[[JobContext], HandlerOutcome]

_registry: dict[JobKind, JobHandler] = {}
_registry_lock = threading.Lock()

# R18: recovery hooks run only under M5's worker lock (never as ordinary startup hooks).
RECOVERY_HOOKS: list[Callable[[AppContext], None]] = []


def register_handler(kind: JobKind, handler: JobHandler) -> None:
    with _registry_lock:
        _registry[JobKind(kind)] = handler


def get_handler(kind: JobKind) -> JobHandler:
    with _registry_lock:
        try:
            return _registry[JobKind(kind)]
        except KeyError:
            raise LookupError(f"No handler registered for job kind {kind}") from None


def clear_handlers() -> None:
    with _registry_lock:
        _registry.clear()


@dataclass(frozen=True)
class HandlerResult:
    state: Literal["completed", "waiting_review", "failed", "cancelled"]
    error_code: ErrorCode | None
    error_detail: str | None
    output_artifact_id: str | None


def run_handler(handler: JobHandler, ctx: JobContext) -> HandlerResult:
    try:
        ctx.cancel.raise_if_cancelled()
        outcome = handler(ctx)
    except JobCancelled:
        return HandlerResult("cancelled", None, None, None)
    except FrameFlowError as exc:
        return HandlerResult("failed", exc.code, redact(exc.message), None)
    except Exception as exc:  # noqa: BLE001 - every unexpected failure becomes INTERNAL_ERROR
        log.error(
            "Job handler failed unexpectedly: %s",
            redact("".join(traceback.format_exception(exc))),
        )
        return HandlerResult(
            "failed", ErrorCode.INTERNAL_ERROR, "Unexpected error; see diagnostic log", None
        )
    detail = redact(outcome.error_detail) if outcome.error_detail else None
    return HandlerResult(outcome.state, outcome.error_code, detail, outcome.output_artifact_id)
