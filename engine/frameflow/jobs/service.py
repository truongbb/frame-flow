from typing import Literal

from pydantic import ValidationError

from frameflow.db.connection import Transaction
from frameflow.db.repositories.jobs import get_job, insert_job, insert_job_attempt
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.rows import update
from frameflow.domain.enums import JobAttemptState, JobKind, JobState
from frameflow.domain.job import Job, JobAttempt, JobEventDraft
from frameflow.domain.types import new_id
from frameflow.errors import (
    AcknowledgementRequired,
    InvalidStateTransition,
    NotFound,
    ValidationFailed,
)
from frameflow.jobs.state_machine import assert_transition


def _job(tx: Transaction, job_id: str) -> Job:
    j = get_job(tx.conn, job_id)
    if j is None:
        raise NotFound("Job not found")
    return j


def _save(
    tx: Transaction,
    j: Job,
    *,
    event_type: Literal["state_changed", "progress"] = "state_changed",
    progress: float | None = None,
    message: str = "",
) -> Job:
    update(tx, "jobs", j)
    source = get_source_video(tx.conn, j.source_video_id) if j.source_video_id else None
    tx.emit(
        JobEventDraft(
            job_id=j.id,
            project_id=j.project_id,
            source_video_id=j.source_video_id,
            job_revision=j.revision,
            batch_id=source.batch_id if source else None,
            event_type=event_type,
            state=j.state,
            step=j.step,
            progress=progress,
            artifact_id=j.output_artifact_id,
            message=message,
        )
    )
    return j


def _position(tx: Transaction) -> int:
    return int(tx.conn.execute("SELECT COALESCE(MAX(queue_position),0)+1 FROM jobs").fetchone()[0])


def create_job(
    tx: Transaction,
    *,
    kind: JobKind,
    project_id: str | None,
    source_video_id: str | None,
    input_snapshot_hash: str,
    max_attempts: int = 3,
    next_job_id: str | None = None,
    step: str = "created",
) -> Job:
    try:
        j = Job(
            id=new_id(),
            project_id=project_id,
            source_video_id=source_video_id,
            kind=kind,
            state=JobState.created,
            step=step,
            input_snapshot_hash=input_snapshot_hash,
            max_attempts=max_attempts,
            next_job_id=next_job_id,
            created_at=tx.now_iso,
            updated_at=tx.now_iso,
        )
    except ValidationError as exc:
        raise ValidationFailed("Invalid job fields") from exc
    insert_job(tx, j)
    # Creation is itself the first durable state change.
    return _save(tx, j, message="Created")


def enqueue_job(tx: Transaction, job_id: str) -> Job:
    j = _job(tx, job_id)
    if j.state != JobState.created:
        raise InvalidStateTransition("Only created jobs can be enqueued directly")
    assert_transition(j.state, JobState.queued)
    return _save(
        tx,
        j.model_copy(
            update={
                "state": JobState.queued,
                "step": "queued",
                "queue_position": _position(tx),
                "revision": j.revision + 1,
                "updated_at": tx.now_iso,
            }
        ),
        message="Queued",
    )


def start_attempt(tx: Transaction, job_id: str) -> tuple[Job, JobAttempt]:
    j = _job(tx, job_id)
    assert_transition(j.state, JobState.running)
    n = j.attempts + 1
    a = JobAttempt(
        id=new_id(),
        job_id=j.id,
        attempt_number=n,
        input_snapshot_hash=j.input_snapshot_hash,
        work_path=f"work/{j.id}/attempt-{n}",
        state=JobAttemptState.running,
        started_at=tx.now_iso,
    )
    insert_job_attempt(tx, a)
    j = _save(
        tx,
        j.model_copy(
            update={
                "state": JobState.running,
                "attempts": n,
                "active_attempt_id": a.id,
                "started_at": tx.now_iso,
                "finished_at": None,
                "queue_position": None,
                "revision": j.revision + 1,
                "updated_at": tx.now_iso,
            }
        ),
        message="Started",
    )
    return j, a


def transition_job(
    tx: Transaction,
    job_id: str,
    to_state: JobState,
    *,
    attempt_state: JobAttemptState | None = None,
    step: str | None = None,
    progress: float | None = None,
    error_code: str | None = None,
    error_detail: str | None = None,
    output_artifact_id: str | None = None,
    message: str = "",
) -> Job:
    j = _job(tx, job_id)
    to_state = JobState(to_state)
    assert_transition(j.state, to_state)
    if j.state == JobState.running:
        if attempt_state is None or attempt_state == JobAttemptState.running:
            raise ValueError("Leaving running requires terminal attempt_state")
        if j.active_attempt_id is None:
            raise ValueError("Running job has no active attempt")
        tx.conn.execute(
            "UPDATE job_attempts SET state=?,finished_at=?,error_code=?,output_artifact_id=? WHERE id=?",
            (attempt_state, tx.now_iso, error_code, output_artifact_id, j.active_attempt_id),
        )
    fields: dict[str, object] = {
        "state": to_state,
        "step": step if step is not None else j.step,
        "revision": j.revision + 1,
        "updated_at": tx.now_iso,
        "error_code": error_code,
        "error_detail": error_detail,
        "output_artifact_id": output_artifact_id,
    }
    if j.state == JobState.running:
        fields["active_attempt_id"] = None
    if to_state in (JobState.completed, JobState.failed, JobState.cancelled):
        fields["finished_at"] = tx.now_iso
    if to_state != JobState.queued:
        fields["queue_position"] = None
    if to_state == JobState.queued:
        fields["queue_position"] = _position(tx)
    result = _save(tx, j.model_copy(update=fields), progress=progress, message=message)
    if to_state == JobState.completed and j.next_job_id:
        enqueue_job(tx, j.next_job_id)
    return result


def checkpoint_job(
    tx: Transaction, job_id: str, *, step: str, progress: float | None, message: str = ""
) -> Job:
    j = _job(tx, job_id)
    if j.state != JobState.running:
        raise InvalidStateTransition("Only running jobs can checkpoint")
    return _save(
        tx,
        j.model_copy(update={"step": step, "revision": j.revision + 1, "updated_at": tx.now_iso}),
        event_type="progress",
        progress=progress,
        message=message,
    )


def cancel_job(tx: Transaction, job_id: str) -> Job:
    return transition_job(
        tx, job_id, JobState.cancelled, attempt_state=JobAttemptState.cancelled, message="Cancelled"
    )


def retry_job(tx: Transaction, job_id: str, *, acknowledge_possible_charge: bool) -> Job:
    from frameflow.db.repositories.provider_requests import (
        acknowledge_provider_requests,
        list_unresolved_provider_requests,
    )

    j = _job(tx, job_id)
    if j.state not in (JobState.failed, JobState.cancelled, JobState.waiting_review):
        raise InvalidStateTransition("Job cannot be retried in its current state")
    assert_transition(j.state, JobState.queued, via_user_retry=True)
    unresolved = list_unresolved_provider_requests(tx.conn, job_id=j.id)
    if unresolved and not acknowledge_possible_charge:
        raise AcknowledgementRequired("Provider may already have charged for this request")
    if unresolved:
        acknowledge_provider_requests(tx, [p.id for p in unresolved])
    return _save(
        tx,
        j.model_copy(
            update={
                "state": JobState.queued,
                "step": "queued",
                "active_attempt_id": None,
                "finished_at": None,
                "error_code": None,
                "error_detail": None,
                "queue_position": _position(tx),
                "revision": j.revision + 1,
                "updated_at": tx.now_iso,
            }
        ),
        message="Retry queued",
    )
