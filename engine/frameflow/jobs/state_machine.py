from collections.abc import Mapping

from frameflow.domain.enums import JobState
from frameflow.errors import InvalidStateTransition

ALLOWED_TRANSITIONS: Mapping[JobState, frozenset[JobState]] = {
    JobState.created: frozenset({JobState.queued, JobState.cancelled}),
    JobState.queued: frozenset({JobState.running, JobState.cancelled}),
    JobState.running: frozenset(
        {JobState.waiting_review, JobState.completed, JobState.failed, JobState.cancelled}
    ),
    JobState.waiting_review: frozenset({JobState.queued, JobState.completed, JobState.cancelled}),
    JobState.failed: frozenset({JobState.queued, JobState.cancelled}),
    JobState.cancelled: frozenset({JobState.queued}),
    JobState.completed: frozenset(),
}


def assert_transition(
    from_state: JobState, to_state: JobState, *, via_user_retry: bool = False
) -> None:
    if to_state not in ALLOWED_TRANSITIONS[from_state] or (
        from_state == JobState.cancelled and not via_user_retry
    ):
        raise InvalidStateTransition(f"Cannot transition {from_state} to {to_state}")
