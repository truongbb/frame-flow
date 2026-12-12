from frameflow.db.connection import Transaction
from frameflow.db.repositories.batches import bump_batch_revision
from frameflow.db.repositories.segments import get_segment, update_segment
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.segment import Segment, SegmentResultUpdate, segment_content_hash
from frameflow.errors import NotFound, RevisionConflict, StaleResult


def cas_editor_revision(
    tx: Transaction,
    source_video_id: str,
    *,
    expected_editor_revision: int,
    expected_active_extraction_id: str | None,
) -> int:
    cur = tx.conn.execute(
        "UPDATE source_videos SET editor_revision=editor_revision+1,updated_at=? WHERE id=? AND editor_revision=? AND active_extraction_id IS ?",
        (tx.now_iso, source_video_id, expected_editor_revision, expected_active_extraction_id),
    )
    if cur.rowcount:
        return expected_editor_revision + 1
    s = get_source_video(tx.conn, source_video_id)
    if s is None:
        raise NotFound("Source not found")
    raise RevisionConflict(
        current_revision=s.editor_revision, current_active_extraction_id=s.active_extraction_id
    )


def bump_editor_revision(tx: Transaction, source_video_id: str) -> int:
    if not tx.conn.execute(
        "UPDATE source_videos SET editor_revision=editor_revision+1,updated_at=? WHERE id=?",
        (tx.now_iso, source_video_id),
    ).rowcount:
        raise NotFound("Source not found")
    source = get_source_video(tx.conn, source_video_id)
    assert source is not None
    return source.editor_revision


def attach_segment_result(
    tx: Transaction, *, segment_id: str, expected_content_hash: str, update: SegmentResultUpdate
) -> int:
    s = get_segment(tx.conn, segment_id)
    if s is None or s.deleted_at is not None:
        raise StaleResult("Segment missing or deleted")
    src = get_source_video(tx.conn, s.source_video_id)
    if src is None or src.active_extraction_id != s.extraction_id:
        raise StaleResult("Extraction no longer active")
    if s.content_hash != expected_content_hash:
        raise StaleResult("Segment changed")
    values = {**s.model_dump(), **update.model_dump(exclude_unset=True)}
    values["content_hash"] = segment_content_hash(
        values["source_text"],
        values["translated_text"],
        values["start_ms"],
        values["end_ms"],
        values["voice_enabled"],
    )
    result = Segment.model_validate(values)
    update_segment(tx, result)
    revision = bump_editor_revision(tx, src.id)
    if src.batch_id and result.review_status != s.review_status:
        bump_batch_revision(tx, src.batch_id)
    return revision
