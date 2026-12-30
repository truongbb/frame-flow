"""Error classification for worker outcomes and UI affordances (M5)."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from frameflow.errors import ErrorCode

if TYPE_CHECKING:
    from frameflow.domain.job import JobAttempt

ErrorClass = Literal["retryable", "needs_user_action", "terminal"]

AUTO_RETRY_CODES: frozenset[ErrorCode] = frozenset(
    {ErrorCode.SIDECAR_INTERRUPTED, ErrorCode.DATABASE_BUSY, ErrorCode.SOURCE_NETWORK_ERROR}
)

# Waits before each automatic retry of one failure kind; the number of entries is how many
# retries that kind gets (still bounded by the job's ``max_attempts``). A dropped connection
# can outlive a short window, so downloads get ten bounded checks with a five-minute cap.
# The download chain derives its total attempt cap from this tuple.
# Codes without an entry here and outside AUTO_RETRY_CODES (sign-in required, video
# unavailable, ...) are never retried automatically: the same request would fail again.
RETRY_BACKOFF_S: dict[ErrorCode, tuple[float, ...]] = {
    ErrorCode.SOURCE_NETWORK_ERROR: (10.0, 30.0, 60.0, 120.0, 180.0, 300.0, 300.0, 300.0, 300.0, 300.0),
    ErrorCode.SOURCE_RATE_LIMITED: (120.0,),
}
_RETRY_LABELS: dict[ErrorCode, str] = {
    ErrorCode.SOURCE_NETWORK_ERROR: "Network error",
    ErrorCode.SOURCE_RATE_LIMITED: "Rate limited by the video host",
}


@dataclass(frozen=True)
class RetryPlan:
    delay_s: float
    message: str


def auto_retry_plan(
    code: str | None, *, same_code_failures: int, attempts: int, max_attempts: int
) -> RetryPlan | None:
    """Whether (and after how long) the worker requeues a failed job on its own.

    ``same_code_failures`` counts this job's attempts that ended with ``code``, including the
    one that just failed.
    """
    if code is None:
        return None
    try:
        error = ErrorCode(code)
    except ValueError:
        return None
    if error != ErrorCode.SOURCE_NETWORK_ERROR and attempts >= max_attempts:
        return None
    backoff = RETRY_BACKOFF_S.get(error)
    if backoff is None:
        return RetryPlan(0.0, "Retry queued") if error in AUTO_RETRY_CODES and attempts < max_attempts else None
    # Download jobs created before the long-tail policy retain max_attempts=4. Once their
    # failure is known to be a transient network error, extend only this bounded network
    # budget; permanent/auth failures never reach this branch.
    effective_max_attempts = max(max_attempts, 1 + len(backoff)) if error == ErrorCode.SOURCE_NETWORK_ERROR else max_attempts
    if attempts >= effective_max_attempts or not 1 <= same_code_failures <= len(backoff):
        return None
    delay = backoff[same_code_failures - 1]
    # Attempts already used by other failures shrink what is left of this budget.
    total = min(len(backoff), same_code_failures - 1 + effective_max_attempts - attempts)
    label = _RETRY_LABELS.get(error, "Temporary error")
    return RetryPlan(delay, f"{label}, retrying in {delay:g} s ({same_code_failures}/{total})")


def _window_plan(code: str | None, window: list[str | None], max_attempts: int) -> RetryPlan | None:
    same = sum(c == code for c in window)
    if code in RETRY_BACKOFF_S:
        # Attempts cut short by an app restart are not the network's fault.
        used = sum(c != ErrorCode.SIDECAR_INTERRUPTED for c in window)
    elif code == ErrorCode.SIDECAR_INTERRUPTED:
        # Restarts have their own budget: they must not eat the last network retry either.
        used = same
    else:
        used = len(window)
    return auto_retry_plan(code, same_code_failures=same, attempts=used, max_attempts=max_attempts)


# Attempt count at each user Retry, per job (in memory: after a restart the replay below still
# ends a run at a failure that was not retried automatically).
_user_retry_from: dict[str, int] = {}
_user_retry_lock = threading.Lock()


def record_user_retry(job_id: str, attempts_so_far: int) -> None:
    """A user's Retry starts a fresh automatic-retry budget after ``attempts_so_far``."""
    with _user_retry_lock:
        _user_retry_from[job_id] = attempts_so_far


def user_retry_boundary(job_id: str) -> int:
    with _user_retry_lock:
        return _user_retry_from.get(job_id, 0)


def retry_plan_for_history(
    attempts: Sequence[JobAttempt], *, max_attempts: int, after_attempt: int = 0
) -> RetryPlan | None:
    """The automatic retry due after the job's latest finished attempt, if any.

    Budgets count only the current run of automatic retries: the history is replayed, and an
    attempt that ended without an automatic retry (success, cancel, review, a failure that
    needed the user) closes the run, so a user's Retry starts a fresh budget. Attempts ended
    by startup recovery (SIDECAR_INTERRUPTED) do not use up a backoff budget. Attempts up to
    ``after_attempt`` (the last user Retry, see ``record_user_retry``) are ignored: that also
    covers a Cancel and Retry while an automatic retry was waiting.
    """
    return _replay(attempts, max_attempts=max_attempts, after_attempt=after_attempt)[0]


def automatic_retries_exhausted(
    attempts: Sequence[JobAttempt], *, max_attempts: int, after_attempt: int = 0
) -> int:
    """Automatic retries made before the latest failure ended their budget (0: none, or one is due)."""
    plan, retries = _replay(attempts, max_attempts=max_attempts, after_attempt=after_attempt)
    return retries if plan is None else 0


def exhausted_detail(detail: str | None, retries: int) -> str:
    note = f"Stopped after {retries} automatic {'retry' if retries == 1 else 'retries'}"
    return f"{detail.rstrip('. ')}. {note}" if detail and detail.strip() else note


def _replay(
    attempts: Sequence[JobAttempt], *, max_attempts: int, after_attempt: int
) -> tuple[RetryPlan | None, int]:
    """The plan after the latest finished attempt, and the retries made when a budget ran out."""
    window: list[str | None] = []
    plan: RetryPlan | None = None
    retries = 0
    for attempt in sorted(attempts, key=lambda a: a.attempt_number):
        if attempt.attempt_number <= after_attempt or attempt.state == "running":
            continue
        retries = 0
        if attempt.state != "failed":
            window, plan = [], None
            continue
        window.append(attempt.error_code)
        plan = _window_plan(attempt.error_code, window, max_attempts)
        if plan is None:
            if attempt.error_code in RETRY_BACKOFF_S:
                # A restart of the app is not a retry of the failure.
                retries = sum(c != ErrorCode.SIDECAR_INTERRUPTED for c in window) - 1
            window = []
    return plan, retries


NEEDS_USER_ACTION_CODES: frozenset[ErrorCode] = frozenset(
    {
        ErrorCode.SOURCE_AUTH_REQUIRED,
        ErrorCode.SOURCE_RATE_LIMITED,
        ErrorCode.SPEND_CAP_REACHED,
        ErrorCode.SPEND_PRICE_UNKNOWN,
        ErrorCode.SPEND_LIMIT_UNSET,
        ErrorCode.PROVIDER_OUTCOME_UNKNOWN,
        ErrorCode.DEPENDENCIES_STALE,
        ErrorCode.ARTIFACT_MISSING,
        ErrorCode.ENCODER_UNAVAILABLE,
        ErrorCode.FFMPEG_UNAVAILABLE,
        ErrorCode.MODEL_NOT_INSTALLED,
        ErrorCode.LOCAL_PROVIDER_UNAVAILABLE,
        ErrorCode.LOCAL_MODEL_MISSING,
        ErrorCode.TTS_LOCAL_OOM,
    }
)


def classify_error(code: str | None) -> ErrorClass | None:
    """A job is ``failed`` with a backoff code only once its automatic retries are used up
    (while one is pending the job is queued without an error), so a rate limit then needs the
    user: "wait and retry later"."""
    if code is None:
        return None
    if code in AUTO_RETRY_CODES:
        return "retryable"
    if code in NEEDS_USER_ACTION_CODES:
        return "needs_user_action"
    return "terminal"
