import sqlite3

import pytest
from frameflow.db.editor_revision import attach_segment_result, cas_editor_revision
from frameflow.db.repositories.segments import get_segment
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.segment import SegmentResultUpdate
from frameflow.errors import RevisionConflict, StaleResult


def test_background_attach_conflicts_with_loaded_revision(app_db, source_with_active_set):
    src, seg = source_with_active_set
    with app_db.transaction() as tx:
        revision = attach_segment_result(
            tx,
            segment_id=seg.id,
            expected_content_hash=seg.content_hash,
            update=SegmentResultUpdate(translated_text="Xin chào", translation_status="complete"),
        )
    assert revision == 2 and get_segment(app_db.connection(), seg.id).translated_text == "Xin chào"
    with pytest.raises(RevisionConflict) as err, app_db.transaction() as tx:
        cas_editor_revision(
            tx,
            src.id,
            expected_editor_revision=1,
            expected_active_extraction_id=src.active_extraction_id,
        )
    assert err.value.details["current_revision"] == 2
    with pytest.raises(StaleResult), app_db.transaction() as tx:
        attach_segment_result(
            tx,
            segment_id=seg.id,
            expected_content_hash=seg.content_hash,
            update=SegmentResultUpdate(translated_text="old"),
        )
    assert get_source_video(app_db.connection(), src.id).editor_revision == 2


def test_atomicity_rolls_back_revision_on_invalid_update(app_db, source_with_active_set):
    src, seg = source_with_active_set
    with pytest.raises(sqlite3.IntegrityError), app_db.transaction() as tx:
        cas_editor_revision(
            tx,
            src.id,
            expected_editor_revision=1,
            expected_active_extraction_id=src.active_extraction_id,
        )
        tx.conn.execute("UPDATE segments SET end_ms=start_ms WHERE id=?", (seg.id,))
    assert get_source_video(app_db.connection(), src.id).editor_revision == 1


def test_inactive_and_deleted_results_rejected(app_db, source_with_active_set):
    _src, seg = source_with_active_set
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE segments SET deleted_at=? WHERE id=?", (tx.now_iso, seg.id))
    with pytest.raises(StaleResult), app_db.transaction() as tx:
        attach_segment_result(
            tx,
            segment_id=seg.id,
            expected_content_hash=seg.content_hash,
            update=SegmentResultUpdate(translated_text="x"),
        )
