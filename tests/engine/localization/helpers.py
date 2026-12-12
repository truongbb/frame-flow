"""Small helpers shared by the M4 handler tests."""

from __future__ import annotations

from frameflow.db.repositories.segments import get_segment, list_active_segments, update_segment
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.rows import select
from frameflow.domain.localization import SegmentRef
from frameflow.domain.provider import ProviderRequest
from frameflow.domain.segment import segment_content_hash
from frameflow.media.localization.jobs import create_translate_job, create_tts_job


def active(db, src):
    s = get_source_video(db.connection(), src.id)
    return list_active_segments(db.connection(), s.active_extraction_id)


def refs(segs):
    return [SegmentRef(segment_id=s.id, content_hash=s.content_hash) for s in segs]


def new_translate_job(db, src, refs=None):
    with db.transaction() as tx:
        return create_translate_job(tx, source=get_source_video(tx.conn, src.id), segment_refs=refs)


def new_tts_job(db, src, refs=None):
    with db.transaction() as tx:
        return create_tts_job(tx, source=get_source_video(tx.conn, src.id), segment_refs=refs)


def provider_rows(db):
    return select(db.connection(), "provider_requests", ProviderRequest, order="created_at, rowid")


def patch_segment(db, segment_id, **fields):
    with db.transaction() as tx:
        s = get_segment(tx.conn, segment_id)
        values = {**s.model_dump(), **fields}
        values["content_hash"] = segment_content_hash(
            values["source_text"],
            values["translated_text"],
            values["start_ms"],
            values["end_ms"],
            values["voice_enabled"],
        )
        update_segment(tx, type(s).model_validate(values))


def patch_source_text(db, segment_id, text):
    patch_segment(db, segment_id, source_text=text)


def patch_translated_text(db, segment_id, text):
    patch_segment(db, segment_id, translated_text=text)


def set_translations(db, segs, texts):
    for s, t in zip(segs, texts, strict=True):
        patch_segment(db, s.id, translated_text=t, translation_status="complete")


def force_waiting_review(db, job_id, code):
    from frameflow.domain.enums import JobAttemptState, JobState
    from frameflow.jobs.service import transition_job

    with db.transaction() as tx:
        transition_job(
            tx,
            job_id,
            JobState.waiting_review,
            attempt_state=JobAttemptState.outcome_unknown,
            error_code=code,
        )


def cancel(db, job_id):
    from frameflow.jobs.service import cancel_job

    with db.transaction() as tx:
        cancel_job(tx, job_id)
