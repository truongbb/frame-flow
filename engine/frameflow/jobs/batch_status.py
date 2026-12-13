"""Batch counters/status/revision from the per-source review state (R7, R23, R24).

M2 owns the review derivation (``compute_source_review``); M5 owns the batch roll-up.
Every call that changes anything performs exactly one ``update_batch`` (revision += 1), so a
member job transition in the same transaction publishes its event with the new revision.
"""

from __future__ import annotations

from frameflow.db.connection import Transaction
from frameflow.db.repositories.batches import get_batch, update_batch
from frameflow.db.repositories.sources import get_source_video, list_sources_by_batch
from frameflow.domain.batch import Batch
from frameflow.domain.enums import BatchStatus
from frameflow.errors import NotFound
from frameflow.services.source_view import compute_source_review


def refresh_batch_status(tx: Transaction, batch_id: str) -> Batch:
    batch = get_batch(tx.conn, batch_id)
    if batch is None:
        raise NotFound("Batch not found")
    if batch.status in (BatchStatus.created, BatchStatus.cancelled):
        return batch
    states = [
        compute_source_review(tx.conn, s).state for s in list_sources_by_batch(tx.conn, batch_id)
    ]
    considered = [s for s in states if s != "pending"]
    status: BatchStatus = BatchStatus(batch.status)
    if any(s == "processing" for s in considered):
        status = BatchStatus.running
    elif any(s == "needs_attention" for s in considered):
        status = BatchStatus.needs_review
    elif considered and all(s == "failed" for s in considered):
        status = BatchStatus.failed
    elif considered:
        status = BatchStatus.completed
    completed_at = (
        tx.now_iso if status == BatchStatus.completed and batch.completed_at is None else None
    )
    return update_batch(
        tx,
        batch_id,
        status=status,
        completed_count=sum(1 for s in states if s == "ready"),
        failed_count=sum(1 for s in states if s == "failed"),
        completed_at=completed_at,
    )


def refresh_source_batch(tx: Transaction, source_video_id: str | None) -> Batch | None:
    """Refresh the batch of a job's source, if the source belongs to one."""
    if source_video_id is None:
        return None
    source = get_source_video(tx.conn, source_video_id)
    if source is None or source.batch_id is None:
        return None
    return refresh_batch_status(tx, source.batch_id)
