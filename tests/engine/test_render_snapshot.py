import json

import pytest
from frameflow.db.editor_revision import bump_editor_revision
from frameflow.db.repositories.artifacts import mark_artifacts_stale
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.segments import get_segment, update_segment
from frameflow.db.repositories.sources import get_source_video, update_source_video
from frameflow.db.repositories.voice_tracks import mark_voice_track_stale
from frameflow.domain.enums import MusicMode
from frameflow.domain.render import AudioMix, Mask, MaskKeyframe
from frameflow.domain.segment import segment_content_hash
from frameflow.domain.source import SeparationArtifacts
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import DependenciesStale, RevisionConflict
from frameflow.media.render import fonts as fonts_module
from frameflow.services.render import (
    BUNDLED_FONT_STEP,
    RenderJobInput,
    create_render_snapshot_and_job,
    ensure_bundled_font_artifact,
    get_render_job_input,
    prepare_render_inputs,
)
from render_fixtures import RENDERER, build_voices, stale_voice


def _count(db, table):
    return db.connection().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _create(db, project, src, *, revision=None, voice_ids=None, purpose="final"):
    prepared = prepare_render_inputs(db, project)
    current = get_source_video(db.connection(), src.id)
    with db.transaction() as tx:
        return create_render_snapshot_and_job(
            tx,
            project=project,
            source_id=src.id,
            expected_editor_revision=revision if revision is not None else current.editor_revision,
            voice_artifact_ids=voice_ids,
            purpose=purpose,
            prepared=prepared,
            renderer=RENDERER,
        )


def _stale_ids(db, project, src, **kw):
    before = (_count(db, "render_snapshots"), _count(db, "jobs"))
    with pytest.raises(DependenciesStale) as e:
        _create(db, project, src, **kw)
    assert (_count(db, "render_snapshots"), _count(db, "jobs")) == before
    assert e.value.code == "DEPENDENCIES_STALE" and e.value.status_code == 409
    return e.value.details["affected_ids"]


def _patch_segment(db, segment_id, **fields):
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
        bump_editor_revision(tx, s.source_video_id)


def _set_audio(db, src, audio):
    with db.transaction() as tx:
        spec = get_render_spec(tx.conn, src.id)
        current = get_source_video(tx.conn, src.id)
        upsert_render_spec(
            tx,
            spec.model_copy(
                update={
                    "revision": current.editor_revision,
                    "value": spec.value.model_copy(update={"audio": audio}),
                }
            ),
        )


def test_snapshot_and_job_created_atomically(app_db, project, render_ready_source):
    r = render_ready_source
    snap, job = _create(app_db, project, r.source)
    assert job.kind == "render" and job.state == "queued"
    assert job.input_snapshot_hash == snap.canonical_sha256
    conn = app_db.connection()
    assert get_render_job_input(conn, job.id) == RenderJobInput(
        snapshot_id=snap.id, purpose="final"
    )
    assert get_job_input(conn, job.id) == {"snapshot_id": snap.id, "purpose": "final"}
    assert [s.id for s in snap.body.segments] == [s.id for s in r.segments]
    assert [s.translated_text for s in snap.body.segments] == ["Xin chào", "Tạm biệt"]
    assert {p.artifact_id for p in snap.body.voice_artifacts} == {
        v.artifact_id for v in r.voice_artifacts
    }
    assert snap.body.voice_track.artifact_id == r.voice_track.id
    assert snap.body.source_artifact.artifact_id == r.source_artifact.id
    assert snap.body.renderer == RENDERER
    assert any(a.artifact_id for a in snap.body.assets)


def test_saved_padded_cover_uses_extraction_bounds_in_editor_and_new_snapshot(
    app_db, project, render_ready_source
):
    from frameflow.media.extraction.cover import main_caption_region
    from frameflow.services.editor.state import load_editor_state

    source = render_ready_source.source
    caption = MaskKeyframe(
        start_ms=0, end_ms=1000, rect=NormalizedRect(x=0.4, y=0.8, width=0.2, height=0.03)
    )
    region = main_caption_region([caption])
    padded = caption.model_copy(update={"rect": region})
    linked = Mask(id=new_id(), rect=region, mode="blur", blur_radius=20, keyframes=[padded])
    logo = Mask(id=new_id(), rect=region, mode="blur", blur_radius=20, keyframes=[padded])
    with app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE extractions SET confidence_summary_json=? WHERE id=?",
            (json.dumps({"subtitle_keyframes": [caption.model_dump(mode="json")]}), source.active_extraction_id),
        )
        spec = get_render_spec(tx.conn, source.id)
        value = spec.value.model_copy(update={
            "subtitle_box": region, "subtitle_box_mask_id": linked.id, "masks": [linked, logo],
        })
        upsert_render_spec(tx, spec.model_copy(update={"value": value}))

    editor = load_editor_state(app_db.connection(), project=project, source_id=source.id)
    snap, _ = _create(app_db, project, source)
    # The box's cover gets the caption's own rect back, timed as the old cover was (0.5 s more
    # at the end) and marked as measured; the other mask is left as it is.
    restored = caption.model_copy(update={"end_ms": 1500, "glyph_height": caption.rect.height})
    for effective in (editor.render_spec, snap.body.render_spec):
        assert effective.subtitle_box == region
        assert effective.masks == [linked.model_copy(update={"keyframes": [restored]}), logo]
    assert get_render_spec(app_db.connection(), source.id).value == value


def test_legacy_snapshot_hash_uses_stored_json_not_new_model_defaults(
    app_db, project, render_ready_source
):
    import json

    from frameflow.db.repositories.snapshots import get_render_snapshot, list_render_snapshots
    from frameflow.domain.hashing import canonical_json, sha256_bytes
    from frameflow.errors import SnapshotCorrupt

    snapshot, _ = _create(app_db, project, render_ready_source.source)
    raw = json.loads(
        app_db.connection()
        .execute("SELECT body_json FROM render_snapshots WHERE id=?", (snapshot.id,))
        .fetchone()[0]
    )
    del raw["render_spec"]["transform"]["mirror"]
    old_bytes = canonical_json(raw)
    legacy_id = new_id()
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO render_snapshots SELECT ?,project_id,source_video_id,schema_version,?, ?,created_at FROM render_snapshots WHERE id=?",
            (legacy_id, old_bytes.decode(), sha256_bytes(old_bytes), snapshot.id),
        )
    restored = get_render_snapshot(app_db.connection(), legacy_id)
    assert restored.body.render_spec.transform.mirror is False
    assert restored.canonical_bytes == old_bytes
    assert (
        list_render_snapshots(app_db.connection(), render_ready_source.source.id)[
            -1
        ].canonical_bytes
        == old_bytes
    )
    corrupt_id = new_id()
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO render_snapshots SELECT ?,project_id,source_video_id,schema_version,body_json,?,created_at FROM render_snapshots WHERE id=?",
            (corrupt_id, "0" * 64, snapshot.id),
        )
    with pytest.raises(SnapshotCorrupt):
        get_render_snapshot(app_db.connection(), corrupt_id)


def test_cleanup_pins_legacy_snapshot_references(
    app_db, project, render_ready_source, make_artifact, frozen_clock
):
    """Cleanup must retain artifacts referenced by a pre-default snapshot."""
    import json

    from frameflow.db.repositories.job_inputs import set_job_input
    from frameflow.db.repositories.snapshots import get_render_snapshot
    from frameflow.domain.hashing import canonical_json, sha256_bytes
    from frameflow.jobs.cleanup import pinned_artifact_ids, plan_cleanup

    snapshot, job = _create(app_db, project, render_ready_source.source)
    archived_track = make_artifact(
        kind="voice_track", rel_path="voice/legacy.wav", content=b"legacy track"
    )
    orphan = make_artifact(kind="voice_track", rel_path="voice/orphan.wav", content=b"orphan track")
    raw = json.loads(
        app_db.connection()
        .execute("SELECT body_json FROM render_snapshots WHERE id=?", (snapshot.id,))
        .fetchone()[0]
    )
    del raw["render_spec"]["transform"]["mirror"]
    raw["voice_track"] = {
        "artifact_id": archived_track.id,
        "sha256": archived_track.sha256,
    }
    old_bytes = canonical_json(raw)
    digest = sha256_bytes(old_bytes)
    legacy_id = new_id()
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO render_snapshots SELECT ?,project_id,source_video_id,schema_version,"
            "?,?,created_at FROM render_snapshots WHERE id=?",
            (legacy_id, old_bytes.decode(), digest, snapshot.id),
        )
        tx.conn.execute("UPDATE jobs SET input_snapshot_hash=? WHERE id=?", (digest, job.id))
        set_job_input(tx, job.id, {"snapshot_id": legacy_id, "purpose": "final"})

    restored = get_render_snapshot(app_db.connection(), legacy_id)
    assert restored.canonical_bytes == old_bytes
    assert archived_track.id in pinned_artifact_ids(app_db.connection(), project.id)
    frozen_clock.advance(8 * 86400000)
    with app_db.transaction() as tx:
        plan = plan_cleanup(tx, project, now=tx.now)
    assert archived_track.id not in plan.artifact_ids
    assert orphan.id in plan.artifact_ids


def test_preview_purpose_creates_preview_render_job(app_db, project, render_ready_source):
    _snap, job = _create(app_db, project, render_ready_source.source, purpose="preview")
    assert job.kind == "preview_render"
    assert get_render_job_input(app_db.connection(), job.id).purpose == "preview"


def test_wrong_editor_revision_is_conflict_and_creates_nothing(
    app_db, project, render_ready_source
):
    src = render_ready_source.source
    before = (_count(app_db, "render_snapshots"), _count(app_db, "jobs"))
    with pytest.raises(RevisionConflict) as e:
        _create(app_db, project, src, revision=src.editor_revision + 5)
    assert e.value.details["current_revision"] == src.editor_revision
    assert (_count(app_db, "render_snapshots"), _count(app_db, "jobs")) == before


def test_missing_voice_is_dependencies_stale_with_ids(app_db, project, render_ready_source):
    r = render_ready_source
    stale_voice(app_db, r.voice_artifacts[1])
    affected = _stale_ids(app_db, project, r.source)
    assert r.segments[1].id in affected and "voice_track" in affected


def test_stale_voice_track_ref_blocks(app_db, project, render_ready_source):
    r = render_ready_source
    with app_db.transaction() as tx:
        mark_voice_track_stale(tx, r.source.id)
    assert _stale_ids(app_db, project, r.source) == ["voice_track"]


def test_overflow_segment_blocks_until_voice_disabled(app_db, project, render_ready_source):
    r = render_ready_source
    _patch_segment(app_db, r.segments[0].id, review_status="needs_review")
    assert _stale_ids(app_db, project, r.source) == [r.segments[0].id]
    for seg in r.segments:
        _patch_segment(app_db, seg.id, voice_enabled=False)
    snap, _job = _create(app_db, project, r.source)
    assert snap.body.voice_track is None and snap.body.voice_artifacts == []


def test_untranslated_segment_blocks(app_db, project, render_ready_source):
    r = render_ready_source
    _patch_segment(app_db, r.segments[1].id, translation_status="pending")
    assert r.segments[1].id in _stale_ids(app_db, project, r.source)


def test_context_stale_translation_does_not_block(app_db, project, render_ready_source):
    r = render_ready_source
    _patch_segment(app_db, r.segments[0].id, translation_status="context_stale")
    snap, _ = _create(app_db, project, r.source)
    assert snap.body.segments[0].id == r.segments[0].id


def test_background_attachment_revision_bump_does_not_stale_renderspec(
    app_db, project, render_ready_source
):
    # R19: RenderSpec.revision records its last editor save; a later editor bump is fine.
    r = render_ready_source
    with app_db.transaction() as tx:
        bump_editor_revision(tx, r.source.id)
    snap, _ = _create(app_db, project, r.source)
    assert snap.body.render_spec_revision == r.spec.revision
    assert snap.body.editor_revision == r.source.editor_revision + 1


def test_existing_music_stream_background_without_vocals_can_render(
    app_db, project, render_ready_source, make_artifact
):
    r = render_ready_source
    bg = make_artifact(
        kind="background",
        rel_path=f"separation/{r.source.id}/background.wav",
        content=b"RIFF-bg",
        source_video_id=r.source.id,
    )
    with app_db.transaction() as tx:
        update_source_video(
            tx,
            r.source.id,
            separation_artifact_ids=SeparationArtifacts(
                vocals_artifact_id=None, background_artifact_id=bg.id
            ),
        )
    _set_audio(app_db, r.source, AudioMix(music_mode=MusicMode.background_only))
    snap, _ = _create(app_db, project, r.source)
    assert [p.artifact_id for p in snap.body.separation] == [bg.id]
    _set_audio(app_db, r.source, AudioMix(music_mode=MusicMode.background_plus_vocals))
    assert _stale_ids(app_db, project, r.source) == ["separation"]


def test_separated_music_mode_requires_ready_stems(app_db, project, render_ready_source):
    r = render_ready_source
    _set_audio(app_db, r.source, AudioMix(music_mode=MusicMode.background_only))
    assert _stale_ids(app_db, project, r.source) == ["separation"]


def test_explicit_voice_ids_must_match_current_voices(
    app_db, project, render_ready_source, make_project
):
    r = render_ready_source
    current = [v.id for v in r.voice_artifacts]
    snap, _ = _create(app_db, project, r.source, voice_ids=current)
    assert len(snap.body.voice_artifacts) == 2
    other = make_project()
    from render_fixtures import build_render_ready_source

    foreign = build_render_ready_source(app_db, other, b"other-media")
    foreign_id = foreign.voice_artifacts[0].id
    assert _stale_ids(app_db, project, r.source, voice_ids=[*current, foreign_id]) == [foreign_id]
    assert _stale_ids(app_db, project, r.source, voice_ids=current[:1]) == [current[1]]


def test_watermark_and_font_assets_pinned_and_checked(
    app_db, project, render_ready_source, make_artifact
):
    from frameflow.domain.render import Watermark
    from frameflow.domain.types import NormalizedRect

    r = render_ready_source
    image = make_artifact(kind="watermark", rel_path="assets/wm.png", content=b"png")
    with app_db.transaction() as tx:
        spec = get_render_spec(tx.conn, r.source.id)
        wm = Watermark(
            id=new_id(),
            kind="image",
            image_artifact_id=image.id,
            rect=NormalizedRect(x=0, y=0, width=0.2, height=0.1),
        )
        upsert_render_spec(
            tx,
            spec.model_copy(update={"value": spec.value.model_copy(update={"watermarks": [wm]})}),
        )
    snap, _ = _create(app_db, project, r.source)
    assert image.id in {a.artifact_id for a in snap.body.assets}
    with app_db.transaction() as tx:
        mark_artifacts_stale(tx, [image.id])
    assert _stale_ids(app_db, project, r.source) == [image.id]


def test_missing_source_artifact_and_extraction_block(app_db, project, render_ready_source):
    r = render_ready_source
    with app_db.transaction() as tx:
        mark_artifacts_stale(tx, [r.source_artifact.id])
    assert r.source.id in _stale_ids(app_db, project, r.source)


def test_source_path_does_not_fall_back_to_another_ready_download(
    app_db, project, render_ready_source
):
    r = render_ready_source
    with app_db.transaction() as tx:
        update_source_video(tx, r.source.id, source_path="sources/current-missing.mp4")
    assert r.source.id in _stale_ids(app_db, project, r.source)


def test_bundled_font_copied_once_per_project(app_db, make_project, bundled_test_font):
    p = make_project()
    a = ensure_bundled_font_artifact(app_db, p)
    b = ensure_bundled_font_artifact(app_db, p)
    assert a.id == b.id and a.kind == "font" and a.producer_step == BUNDLED_FONT_STEP
    assert a.sha256 == fonts_module.bundled_face("Noto Sans").sha256


def test_bundled_font_recopied_when_file_deleted(app_db, make_project, bundled_test_font):
    from pathlib import Path

    p = make_project()
    a = ensure_bundled_font_artifact(app_db, p)
    (Path(p.root_path) / a.path).unlink()
    b = ensure_bundled_font_artifact(app_db, p)
    assert b.id != a.id and (Path(p.root_path) / b.path).is_file()


def test_unshipped_bundled_font_is_artifact_missing(app_db, make_project, tmp_path, monkeypatch):
    from frameflow.errors import ArtifactMissing

    monkeypatch.setattr(fonts_module, "FONTS_DIR", tmp_path / "nowhere")
    with pytest.raises(ArtifactMissing):
        ensure_bundled_font_artifact(app_db, make_project())


def test_get_render_job_input_none_for_other_kinds(app_db, make_job):
    job = make_job(kind="extract")
    assert get_render_job_input(app_db.connection(), job.id) is None


def test_voices_rebuilt_after_retranslation_are_accepted(app_db, project, render_ready_source):
    r = render_ready_source
    _patch_segment(app_db, r.segments[0].id, translated_text="Chào bạn")
    assert r.segments[0].id in _stale_ids(app_db, project, r.source)
    build_voices(app_db, project, r.source.id)
    snap, _ = _create(app_db, project, r.source)
    assert snap.body.segments[0].translated_text == "Chào bạn"
