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
    if to_state == JobState.completed:
        # Lazy: the workflow hand-off reaches into the AI run layer.
        from frameflow.services.workflow_start import on_job_completed

        on_job_completed(tx, result)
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


def retry_job(
    tx: Transaction,
    job_id: str,
    *,
    acknowledge_possible_charge: bool,
    message: str = "Retry queued",
    automatic: bool = False,
) -> Job:
    """Requeue a failed, cancelled or reviewed job.

    A user's retry (``automatic=False``) also gives the job a fresh automatic-retry budget.
    """
    from frameflow.db.repositories.provider_requests import (
        acknowledge_provider_requests,
        list_unresolved_provider_requests,
    )

    resumed = tx.conn.execute(
        "SELECT replacement_job_id FROM job_resumptions WHERE failed_job_id=?", (job_id,)
    ).fetchone()
    if resumed:
        replacement = _job(tx, resumed[0])
        if replacement.state in (JobState.queued, JobState.running, JobState.completed):
            return replacement
        return retry_job(
            tx,
            replacement.id,
            acknowledge_possible_charge=acknowledge_possible_charge,
            message=message,
            automatic=automatic,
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
    fresh_voice = _resume_local_voice_with_reference(tx, j)
    if fresh_voice is not None:
        return fresh_voice
    if not automatic:
        from frameflow.jobs.policy import record_user_retry

        attempts_so_far = j.attempts
        tx.after_commit(lambda: record_user_retry(j.id, attempts_so_far))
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
        message=message,
    )


def _resume_local_voice_with_reference(tx: Transaction, job: Job) -> Job | None:
    """A saved reference replaces a failed local TTS run, keeping earlier pipeline outputs.

    Frozen inputs stay immutable. This special recovery applies only when F5 originally
    failed without a reference; normal retries retain their existing snapshot and billing rules.
    """
    if job.kind != JobKind.tts or job.error_code != "TTS_LOCAL_FAILED" or not job.source_video_id:
        return None
    from frameflow.db.repositories.job_inputs import get_job_input
    from frameflow.db.repositories.localization import (
        get_effective_provider_config,
        get_localization_run,
    )
    from frameflow.domain.localization import LocalizationJobInput, ProviderRole
    from frameflow.domain.preset import LocalizationSettings
    from frameflow.media.localization.jobs import create_tts_job

    run = get_localization_run(tx.conn, job.id)
    source = get_source_video(tx.conn, job.source_video_id)
    if not run or source is None or source.localization_settings is None:
        return None
    from frameflow.db.repositories.workflow import effective_voice_engine
    from frameflow.domain.voice_engine import is_clone_adapter
    from frameflow.media.localization.voice_engine import effective_localization_settings

    settings = effective_localization_settings(tx.conn, source)
    assert settings is not None
    previous = LocalizationSettings.model_validate(run["settings"])
    config = get_effective_provider_config(tx.conn, settings.voice.provider, ProviderRole.tts)
    frozen_config = run.get("voice_config")
    if (config is None or not is_clone_adapter(config.adapter) or not isinstance(frozen_config, dict)
            or not is_clone_adapter(frozen_config.get("adapter", ""))
            or previous.voice.reference_artifact_id is not None
            or settings.voice.reference_artifact_id is None
            or previous.translation_profile != settings.translation_profile
            or run.get("active_extraction_id") != source.active_extraction_id):
        return None
    # Do not branch a second active pipeline from an old error card.
    active = tx.conn.execute(
        "SELECT id FROM jobs WHERE source_video_id=? AND state IN ('queued','running') LIMIT 1",
        (source.id,),
    ).fetchone()
    if active:
        raise InvalidStateTransition("This video is already processing. Wait for its current step.")
    if job.next_job_id and _job(tx, job.next_job_id).state != JobState.created:
        raise InvalidStateTransition("The next pipeline step has already started")
    value = get_job_input(tx.conn, job.id)
    if value is None:
        return None
    inp = LocalizationJobInput.model_validate(value)
    if inp.voice_engine is not None and inp.voice_engine != effective_voice_engine(tx.conn, source.id):
        return None
    replacement = create_tts_job(
        tx, source=source, segment_refs=None if inp.scope == "auto" else inp.segment_refs,
        next_job_id=job.next_job_id,
    )
    tx.conn.execute(
        "INSERT INTO job_resumptions(failed_job_id,replacement_job_id,created_at) VALUES(?,?,?)",
        (job.id, replacement.id, tx.now_iso),
    )
    return enqueue_job(tx, replacement.id)
