import pytest
from frameflow.api.schemas.editor import EditorSaveRequest
from frameflow.db.repositories.segments import get_segment, list_active_segments
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.render import default_render_spec_value
from frameflow.domain.types import new_id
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


def _save_with(app_db, project, s, *, rev=1, style=None, library_style_fields=None, **spec):
    request = req(s, rev=rev).model_dump(mode="json")
    request["render_spec"]["subtitle_style"].update(style or {})
    request["render_spec"].update(spec)
    if library_style_fields is not None:
        request["library_style_fields"] = library_style_fields
    return save_editor_draft(
        app_db,
        project=project,
        source_id=s.source.id,
        request=EditorSaveRequest.model_validate(request),
    )


def test_editor_save_does_not_own_the_fields_a_library_style_set(app_db, project, make_active_set):
    from frameflow.db.repositories.render_specs import get_render_spec

    s = make_active_set()
    _save_with(
        app_db,
        project,
        s,
        style={"outline_px": 5.0, "font_size_px": 60},
        library_style_fields=["outline_px"],
    )
    saved = get_render_spec(app_db.connection(), s.source.id).value
    assert saved.subtitle_style.outline_px == 5.0 and saved.subtitle_style.font_size_px == 60
    assert saved.user_style_fields == ["font_size_px"]


def test_editor_save_releases_a_field_the_library_sets_again(app_db, project, make_active_set):
    from frameflow.db.repositories.render_specs import get_render_spec

    s = make_active_set()
    _save_with(app_db, project, s, style={"outline_px": 5.0})
    assert get_render_spec(app_db.connection(), s.source.id).value.user_style_fields == [
        "outline_px"
    ]
    _save_with(app_db, project, s, rev=2, style={"outline_px": 2.0}, library_style_fields=["outline_px"])
    assert get_render_spec(app_db.connection(), s.source.id).value.user_style_fields == []


def test_editor_save_refuses_a_missing_library_copy_with_a_clear_message(
    app_db, project, make_active_set
):
    s = make_active_set()
    with pytest.raises(ValidationFailed) as e:
        _save_with(app_db, project, s, style={"font_artifact_id": new_id()})
    assert "subtitle style font" in str(e.value).lower()
    assert "add it again" in str(e.value).lower()
    watermark = {
        "id": new_id(),
        "kind": "image",
        "image_artifact_id": new_id(),
        "rect": {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.1},
    }
    with pytest.raises(ValidationFailed) as e:
        _save_with(app_db, project, s, watermarks=[watermark])
    assert "Watermark 1" in str(e.value) and "add it again" in str(e.value).lower()
