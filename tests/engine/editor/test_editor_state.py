from unittest.mock import patch

import pytest
from frameflow.db.repositories.artifacts import mark_artifacts_stale
from frameflow.db.repositories.render_specs import upsert_render_spec
from frameflow.db.repositories.sources import update_source_video
from frameflow.domain.render import RenderSpec, default_render_spec_value
from frameflow.domain.types import new_id
from frameflow.errors import NotFound
from frameflow.services.editor.preview import build_preview_manifest
from frameflow.services.editor.state import load_editor_state


def test_state_uses_current_voice_keys(app_db, project, make_active_set, make_voice):
    s = make_active_set(texts=("A", "B", "C"))
    make_voice(s.segments[0])
    make_voice(s.segments[1], status="stale")
    state = load_editor_state(app_db.connection(), project=project, source_id=s.source.id)
    assert [x.voice.state for x in state.segments] == ["ready", "stale", "missing"]
    assert state.dependencies.voice_stale == [s.segments[1].id]
    assert state.dependencies.voice_missing == [s.segments[2].id]
    assert state.editor_revision == 1


def test_overflow_voice_can_be_auditioned_without_becoming_render_ready(
    app_db, project, make_active_set, make_voice
):
    active = make_active_set(texts=("A",))
    voice = make_voice(active.segments[0], status="failed")
    state = load_editor_state(app_db.connection(), project=project, source_id=active.source.id)
    assert state.segments[0].voice.state == "failed"
    assert state.segments[0].voice.artifact_id == voice.artifact_id
    assert state.segments[0].voice.duration_ms == voice.duration_ms
    assert state.dependencies.voice_failed == [active.segments[0].id]
    assert state.dependencies.voice_track.state != "ready"


def test_state_cross_project_is_404(app_db, make_project, make_active_set):
    s = make_active_set()
    with pytest.raises(NotFound):
        load_editor_state(app_db.connection(), project=make_project(), source_id=s.source.id)


def test_preview_and_dependencies_follow_current_source_and_proxy_paths(
    app_db, project, make_active_set, make_artifact
):
    s = make_active_set()
    old_source = make_artifact(
        kind="source", rel_path="sources/old.mp4", content=b"old", source_video_id=s.source.id
    )
    current_source = make_artifact(
        kind="source",
        rel_path="sources/current.mp4",
        content=b"current",
        source_video_id=s.source.id,
    )
    old_proxy = make_artifact(
        kind="proxy", rel_path="previews/old.mp4", content=b"old-proxy", source_video_id=s.source.id
    )
    current_proxy = make_artifact(
        kind="proxy",
        rel_path="previews/current.mp4",
        content=b"current-proxy",
        source_video_id=s.source.id,
    )
    with app_db.transaction() as tx:
        update_source_video(
            tx, s.source.id, source_path=current_source.path, proxy_path=current_proxy.path
        )
        # Force the historical rows to be enumerated first regardless of SQL's
        # incidental ordering. The current paths must still decide identity.
        tx.conn.execute(
            "UPDATE artifacts SET created_at='2026-12-01T00:00:00.000Z' WHERE id IN (?,?)",
            (old_source.id, old_proxy.id),
        )
    manifest = build_preview_manifest(app_db.connection(), project=project, source_id=s.source.id)
    assert manifest.source_media.artifact_id == current_source.id
    assert manifest.proxy_media.artifact_id == current_proxy.id
    assert manifest.playback.artifact_id == current_proxy.id
    assert manifest.dependencies.media == "ready"

    with app_db.transaction() as tx:
        mark_artifacts_stale(tx, [current_source.id, current_proxy.id])
    missing = build_preview_manifest(app_db.connection(), project=project, source_id=s.source.id)
    assert missing.source_media is None and missing.proxy_media is None
    assert missing.playback is None and missing.dependencies.media == "missing"
    state = load_editor_state(app_db.connection(), project=project, source_id=s.source.id)
    assert state.dependencies.media == "missing"


@pytest.mark.parametrize("availability", ["stale", "foreign", "ready"])
def test_preview_exposes_only_ready_project_font(
    availability, app_db, project, make_project, make_active_set, make_artifact
):
    s = make_active_set()
    font = make_artifact(
        kind="font",
        rel_path="assets/custom.ttf",
        content=b"font",
        project_override=make_project() if availability == "foreign" else project,
    )
    spec = default_render_spec_value()
    spec = spec.model_copy(
        update={
            "subtitle_style": spec.subtitle_style.model_copy(
                update={
                    "font_artifact_id": font.id,
                    "font_family": "Custom font",
                }
            )
        }
    )
    with app_db.transaction() as tx:
        upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(),
                source_video_id=s.source.id,
                revision=s.source.editor_revision,
                value=spec,
                updated_at=tx.now_iso,
            ),
        )
        if availability == "stale":
            mark_artifacts_stale(tx, [font.id])
    manifest = build_preview_manifest(app_db.connection(), project=project, source_id=s.source.id)
    assert any(ref.artifact_id == font.id for ref in manifest.fonts) is (availability == "ready")


@pytest.mark.parametrize("kind,field", [("render", "render"), ("preview_render", "preview_render")])
def test_latest_output_uses_insertion_order_when_timestamps_tie(
    kind, field, app_db, project, make_active_set, make_job
):
    s = make_active_set()
    with patch(
        "frameflow.jobs.service.new_id", return_value="ffffffff-ffff-4fff-afff-ffffffffffff"
    ):
        older = make_job(
            kind=kind, state="completed", project_id=project.id, source_video_id=s.source.id
        )
    with patch(
        "frameflow.jobs.service.new_id", return_value="00000000-0000-4000-a000-000000000000"
    ):
        newer = make_job(
            kind=kind, state="queued", project_id=project.id, source_video_id=s.source.id
        )
    assert older.created_at == newer.created_at and older.id > newer.id
    state = load_editor_state(app_db.connection(), project=project, source_id=s.source.id)
    output = getattr(state.dependencies, field)
    assert output.job_id == newer.id and output.job_state == "queued" and output.state == "none"
