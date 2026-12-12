import pytest
from frameflow.db.repositories.jobs import check_attempt_fence, get_job, list_job_attempts
from frameflow.domain.enums import JobAttemptState, JobState
from frameflow.errors import AttemptFenceRejected, InvalidStateTransition
from frameflow.jobs.service import (
    cancel_job,
    checkpoint_job,
    retry_job,
    start_attempt,
    transition_job,
)
from frameflow.jobs.state_machine import ALLOWED_TRANSITIONS, assert_transition


@pytest.mark.parametrize("before", list(JobState))
@pytest.mark.parametrize("after", list(JobState))
def test_transition_matrix(before, after):
    if after in ALLOWED_TRANSITIONS[before]:
        assert_transition(before, after, via_user_retry=True)
    else:
        with pytest.raises(InvalidStateTransition):
            assert_transition(before, after, via_user_retry=True)


def test_cancel_retry_fence_and_monotonic_attempts(app_db, make_job, publisher):
    job = make_job(state="queued")
    publisher.published.clear()
    with app_db.transaction() as tx:
        job, a1 = start_attempt(tx, job.id)
    with app_db.transaction() as tx:
        cancel_job(tx, job.id)
    with app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
        job, a2 = start_attempt(tx, job.id)
    with pytest.raises(AttemptFenceRejected):
        check_attempt_fence(
            app_db.connection(), job_id=job.id, attempt_id=a1.id, input_snapshot_hash="a" * 64
        )
    check_attempt_fence(
        app_db.connection(), job_id=job.id, attempt_id=a2.id, input_snapshot_hash="a" * 64
    )
    assert [a.attempt_number for a in list_job_attempts(app_db.connection(), job.id)] == [1, 2]
    assert [e.job_revision for e in publisher.published] == [3, 4, 5, 6]
    assert all(e.source_video_id == job.source_video_id for e in publisher.published)


def test_checkpoint_revision_and_leaving_running_requires_attempt_state(
    app_db, make_job, publisher
):
    job = make_job(state="running")
    publisher.published.clear()
    with app_db.transaction() as tx:
        changed = checkpoint_job(tx, job.id, step="working", progress=0.4)
    assert changed.revision == job.revision + 1 and publisher.published[0].event_type == "progress"
    with pytest.raises(ValueError), app_db.transaction() as tx:
        transition_job(tx, job.id, JobState.completed)


def test_completion_queues_next_atomically(app_db, make_job, publisher):
    nxt = make_job()
    job = make_job(state="running", next_job_id=nxt.id)
    publisher.published.clear()
    with app_db.transaction() as tx:
        transition_job(tx, job.id, JobState.completed, attempt_state=JobAttemptState.completed)
    assert get_job(app_db.connection(), nxt.id).state == "queued" and len(publisher.published) == 2
