import pytest
from frameflow.api.schemas.editor import EditorSaveRequest
from frameflow.db.repositories.segments import get_segment, list_active_segments
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.render import default_render_spec_value
from frameflow.errors import RevisionConflict, ValidationFailed
from frameflow.services.editor.save import save_editor_draft


def req(s, commands=(), rev=1):
    return EditorSaveRequest.model_validate(
        {
            "expected_editor_revision": rev,
            "expected_active_extraction_id": s.extraction_id,
            "commands": list(commands),
            "render_spec": default_render_spec_value().model_dump(mode="json"),
        }
    )


def test_save_and_context_invalidation(app_db, project, make_active_set):
    s = make_active_set()
    out = save_editor_draft(
        app_db,
        project=project,
        source_id=s.source.id,
        request=req(s, [{"op": "patch", "id": s.segments[3].id, "source_text": "changed"}]),
    )
    assert out.state.editor_revision == 2
    assert get_segment(app_db.connection(), s.segments[3].id).translation_status == "stale"
    assert get_segment(app_db.connection(), s.segments[1].id).translation_status == "context_stale"
    assert get_segment(app_db.connection(), s.segments[3].id).user_edited_at is not None


def test_invalid_save_rolls_back_cas(app_db, project, make_active_set):
    s = make_active_set()
    with pytest.raises(ValidationFailed):
        save_editor_draft(
            app_db,
            project=project,
            source_id=s.source.id,
            request=req(s, [{"op": "patch", "id": s.segments[0].id, "end_ms": 50000}]),
        )
    assert get_source_video(app_db.connection(), s.source.id).editor_revision == 1
    assert len(list_active_segments(app_db.connection(), s.extraction_id)) == 7


def test_split_ids_ordinals_and_conflict(app_db, project, make_active_set):
    s = make_active_set()
    out = save_editor_draft(
        app_db,
        project=project,
        source_id=s.source.id,
        request=req(
            s,
            [
                {
                    "op": "split",
                    "id": s.segments[0].id,
                    "at_ms": 500,
                    "left": {"draft_id": "draft:l", "source_text": "a", "translated_text": None},
                    "right": {"draft_id": "draft:r", "source_text": "b", "translated_text": None},
                }
            ],
        ),
    )
    assert set(out.id_map) == {"draft:l", "draft:r"}
    assert [x.ordinal for x in out.state.segments] == list(range(8))
    with pytest.raises(RevisionConflict):
        save_editor_draft(app_db, project=project, source_id=s.source.id, request=req(s))


def test_added_music_must_be_a_music_file_of_the_project(
    app_db, project, make_active_set, make_artifact, make_project
):
    from frameflow.db.repositories.render_specs import get_render_spec

    s = make_active_set()
    song = make_artifact(kind="music", rel_path="assets/song.m4a", content=b"a")
    image = make_artifact(kind="watermark", rel_path="assets/w.png", content=b"b")
    foreign = make_artifact(
        kind="music", rel_path="assets/x.m4a", content=b"c", project_override=make_project()
    )

    def save(artifact_id):
        request = req(s).model_dump(mode="json")
        request["render_spec"]["audio"]["music_artifact_id"] = artifact_id
        return save_editor_draft(
            app_db,
            project=project,
            source_id=s.source.id,
            request=EditorSaveRequest.model_validate(request),
        )

    for bad in (image.id, foreign.id):
        with pytest.raises(ValidationFailed) as e:
            save(bad)
        assert "render_spec.audio.music_artifact_id" in e.value.field_errors
    state = save(song.id).state
    assert get_render_spec(app_db.connection(), s.source.id).value.audio.music_artifact_id == song.id
    assert (song.id, "music") in {(a.artifact_id, a.kind) for a in state.assets}
