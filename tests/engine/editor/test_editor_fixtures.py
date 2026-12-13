"""Editor fixtures (Task 1): active sets, voices and the voice track built through repositories."""

from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.segment import segment_content_hash
from frameflow.media.localization.voice_deps import check_voice_dependencies


def test_make_active_set_builds_an_active_revision_1_set(app_db, make_active_set):
    s = make_active_set(gap_ms=200)
    src = get_source_video(app_db.connection(), s.source.id)
    assert src.editor_revision == 1 and src.active_extraction_id == s.extraction_id
    assert [(x.start_ms, x.end_ms) for x in s.segments[:2]] == [(0, 1000), (1200, 2200)]
    assert list_active_segments(app_db.connection(), s.extraction_id) == s.segments
    assert (src.width, src.height) == (1920, 1080)
    assert all(x.translated_text == f"vi-{x.source_text}" for x in s.segments)
    assert {x.translation_status for x in s.segments} == {"complete"}


def test_make_active_set_can_join_a_batch(app_db, make_active_set, make_batch):
    batch = make_batch()
    s = make_active_set(texts=("A",), batch=batch)
    assert get_source_video(app_db.connection(), s.source.id).batch_id == batch.id


def test_make_segment_is_a_valid_pure_model(make_segment):
    seg = make_segment(source_text="x", translated_text=None, start_ms=5, end_ms=9)
    assert seg.content_hash == segment_content_hash("x", None, 5, 9, True)
    assert (seg.translation_status, seg.review_status) == ("complete", "untouched")


def test_ready_voices_and_track_satisfy_m4_voice_dependencies(
    app_db, make_active_set, make_voice, make_voice_track
):
    s = make_active_set(texts=("A", "B"))
    va = make_voice(s.segments[0])
    make_voice(s.segments[1])
    report = check_voice_dependencies(app_db.connection(), s.source.id)
    assert report.voice_artifacts[s.segments[0].id] == va
    assert report.missing_segment_ids == [] and report.voice_track is None
    track = make_voice_track(s.source)
    assert check_voice_dependencies(app_db.connection(), s.source.id).voice_track == track


def test_stale_and_failed_voices_are_not_ready(app_db, make_active_set, make_voice):
    s = make_active_set(texts=("A", "B", "C"))
    make_voice(s.segments[0], status="stale")
    make_voice(s.segments[1], status="failed")
    report = check_voice_dependencies(app_db.connection(), s.source.id)
    assert report.voice_artifacts == {}
    assert report.missing_segment_ids == [s.segments[0].id, s.segments[2].id]
    assert report.overflow_segment_ids == [s.segments[1].id]
