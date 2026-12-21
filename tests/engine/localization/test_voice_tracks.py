import pytest
from frameflow.db.repositories.voice_tracks import (
    get_voice_track,
    mark_voice_track_stale,
    record_voice_track,
)
from frameflow.domain.artifact import VoiceArtifact
from frameflow.domain.segment import segment_content_hash
from frameflow.domain.types import new_id
from frameflow.domain.voice_track import voice_track_config_hash


def test_record_then_mark_stale_then_record_clears(app_db, localized_source, make_artifact):
    s, _ = localized_source([(0, 1000, "一")])
    a1 = make_artifact(
        kind="voice_track",
        rel_path="work/j/attempt-1/voice-track.wav",
        content=b"1",
        source_video_id=s.id,
    )
    with app_db.transaction() as tx:
        ref = record_voice_track(tx, s.id, a1.id)
    assert ref.stale is False and get_voice_track(app_db.connection(), s.id).artifact_id == a1.id
    with app_db.transaction() as tx:
        mark_voice_track_stale(tx, s.id)
    assert get_voice_track(app_db.connection(), s.id).stale is True
    a2 = make_artifact(
        kind="voice_track",
        rel_path="work/j/attempt-2/voice-track.wav",
        content=b"2",
        source_video_id=s.id,
    )
    with app_db.transaction() as tx:
        record_voice_track(tx, s.id, a2.id)
    r = get_voice_track(app_db.connection(), s.id)
    assert (r.artifact_id, r.stale) == (a2.id, False)


def test_mark_stale_without_row_is_noop(app_db, localized_source):
    s, _ = localized_source([(0, 1000, "一")])
    with app_db.transaction() as tx:
        mark_voice_track_stale(tx, s.id)
    assert get_voice_track(app_db.connection(), s.id) is None


def test_source_voice_tracks_columns(app_db):
    cols = {r[1] for r in app_db.connection().execute("PRAGMA table_info(source_voice_tracks)")}
    assert cols == {"source_video_id", "artifact_id", "stale", "updated_at", "voice_engine"}


def _va(seg, artifact_id):
    return VoiceArtifact(
        id=new_id(),
        segment_id=seg.id,
        artifact_id=artifact_id,
        provider="p",
        model="m",
        voice="v",
        input_hash="a" * 64,
        config_hash="b" * 64,
        path="v.wav",
        duration_ms=1,
        status="ready",
        created_at="2026-12-11T08:00:00.000Z",
    )


def _with(seg, **kw):
    values = {**seg.model_dump(), **kw}
    values["content_hash"] = segment_content_hash(
        values["source_text"],
        values["translated_text"],
        values["start_ms"],
        values["end_ms"],
        values["voice_enabled"],
    )
    return type(seg).model_validate(values)


def test_voice_track_config_hash_ignores_disabled_segments_and_tracks_timing(localized_source):
    _, (a, b) = localized_source([(0, 1000, "一"), (1500, 2500, "二")])
    b = _with(b, voice_enabled=False)
    va = _va(a, new_id())
    base = voice_track_config_hash([a, b], [va])
    assert voice_track_config_hash([b, a], [va]) == base
    assert (
        voice_track_config_hash(
            [a, _with(b, source_text="改", end_ms=2600)], [va, _va(b, new_id())]
        )
        == base
    )
    assert voice_track_config_hash([_with(a, end_ms=1100), b], [va]) != base
    assert voice_track_config_hash([a, b], [_va(a, new_id())]) != base


def test_voice_track_config_hash_requires_voice_for_enabled_segment(localized_source):
    _, (a,) = localized_source([(0, 1000, "一")])
    with pytest.raises(KeyError):
        voice_track_config_hash([a], [])
