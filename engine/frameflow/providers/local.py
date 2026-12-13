"""The call path shared by local (keyless, free) providers: no ledger, no spend, no key.

A local call is gated exactly like a paid one before any inference: one transaction checks the
attempt fence and the caller's currency check (the same ``pre_send_validate`` the paid path
uses). It never creates a ProviderRequest row, never reserves spend and can never end in
``PROVIDER_OUTCOME_UNKNOWN``: nothing left the machine, so a failed call is simply retried.
Results are promoted by the handlers' existing fenced attachment code.
"""

from __future__ import annotations

from collections.abc import Callable

from frameflow.db.connection import Transaction
from frameflow.db.repositories.jobs import check_attempt_fence
from frameflow.jobs.handlers import JobContext


def run_local_call[R](
    ctx: JobContext,
    *,
    pre_check: Callable[[Transaction], None] | None,
    call: Callable[[], R],
) -> R:
    with ctx.db.transaction() as tx:
        check_attempt_fence(
            tx.conn,
            job_id=ctx.job.id,
            attempt_id=ctx.attempt.id,
            input_snapshot_hash=ctx.job.input_snapshot_hash,
        )
        if pre_check is not None:
            pre_check(tx)
    ctx.cancel.raise_if_cancelled()
    value = call()
    ctx.cancel.raise_if_cancelled()
    return value
