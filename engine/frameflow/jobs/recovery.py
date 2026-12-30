import logging
from dataclasses import dataclass

from frameflow.db.connection import Database
from frameflow.db.repositories.jobs import list_job_attempts, list_jobs
from frameflow.db.repositories.provider_requests import (
    RecoveryResult,
    list_unresolved_provider_requests,
    recover_provider_requests_on_startup,
)
from frameflow.domain.enums import JobAttemptState, JobState
from frameflow.errors import ErrorCode
from frameflow.jobs.batch_status import refresh_source_batch
from frameflow.jobs.policy import retry_plan_for_history, user_retry_boundary
from frameflow.jobs.service import retry_job, transition_job

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class StartupRecovery:
    interrupted_job_ids: list[str]
    requeued_job_ids: list[str]
    outcome_unknown_job_ids: list[str]
    provider: RecoveryResult


def recover_on_startup(
    db: Database, *, offline_projects: frozenset[str] = frozenset()
) -> StartupRecovery:
    interrupted = []
    requeued = []
    unknown = []
    with db.transaction() as tx:
        provider = recover_provider_requests_on_startup(tx)
        for job in list_jobs(tx.conn, state=JobState.running):
            unresolved = list_unresolved_provider_requests(tx.conn, job_id=job.id)
            if unresolved:
                transition_job(
                    tx,
                    job.id,
                    JobState.waiting_review,
                    attempt_state=JobAttemptState.outcome_unknown,
                    error_code=ErrorCode.PROVIDER_OUTCOME_UNKNOWN,
                    error_detail="Provider outcome requires review",
                    message="Provider outcome unknown",
                )
                unknown.append(job.id)
            else:
                transition_job(
                    tx,
                    job.id,
                    JobState.failed,
                    attempt_state=JobAttemptState.failed,
                    error_code=ErrorCode.SIDECAR_INTERRUPTED,
                    error_detail="Sidecar interrupted",
                    message="Interrupted",
                )
                interrupted.append(job.id)
                # A project whose folder is missing did not fail the job: it waits, requeued,
                # without the interruption using up one of its attempts.
                # The budget counts attempts since the user's last Retry (see policy).
                again = retry_plan_for_history(
                    list_job_attempts(tx.conn, job.id),
                    max_attempts=job.max_attempts,
                    after_attempt=user_retry_boundary(job.id),
                )
                if again is not None or job.project_id in offline_projects:
                    retry_job(tx, job.id, acknowledge_possible_charge=False, automatic=True)
                    requeued.append(job.id)
            refresh_source_batch(tx, job.source_video_id)
    return StartupRecovery(interrupted, requeued, unknown, provider)
