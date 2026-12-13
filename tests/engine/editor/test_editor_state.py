import pytest
from frameflow.errors import NotFound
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


def test_state_cross_project_is_404(app_db, make_project, make_active_set):
    s = make_active_set()
    with pytest.raises(NotFound):
        load_editor_state(app_db.connection(), project=make_project(), source_id=s.source.id)
