from pathlib import Path

import pytest
from frameflow.ai import content, runs
from frameflow.db.editor_revision import bump_editor_revision
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.repositories.workflow import put_workflow_settings
from frameflow.domain.workflow import WorkflowSettings
from frameflow.errors import AttemptFenceRejected, InvalidStateTransition, RevisionConflict

pytest_plugins = ("tests.engine.ai.test_runs",)


def test_ai_mutation_provenance_and_idempotent_replay(run_context, source_with_active_set):
    ctx, create = run_context
    src, cue = source_with_active_set
    create(src)
    run = runs.claim(ctx.db)
    commands = [{"op": "patch", "id": cue.id, "source_text": "您好"}]
    applied = content.apply_segment_changes(ctx, run, commands, "Frame proof", ["frame-1"], "1")
    assert applied["applied_revision"] == src.editor_revision + 1
    assert (
        content.apply_segment_changes(ctx, run, commands, "Frame proof", ["frame-1"], "1")
        == applied
    )
    after = list_active_segments(ctx.db.connection(), src.active_extraction_id)[0]
    assert after.source_text == "您好"
    assert after.user_edited_at is None
    row = ctx.db.connection().execute("SELECT * FROM ai_content_revisions").fetchone()
    assert row["actor"] == "ai" and row["reason"] == "Frame proof"
    assert "frame-1" in row["evidence_ids"]


def test_content_write_fenced_by_cancel_and_edit(run_context, source_with_active_set, project):
    ctx, create = run_context
    src, cue = source_with_active_set
    view = create(src)
    run = runs.claim(ctx.db)
    commands = [{"op": "delete", "id": cue.id}]
    with ctx.db.transaction() as tx:
        bump_editor_revision(tx, src.id)
    with pytest.raises(RevisionConflict):
        content.apply_segment_changes(ctx, run, commands, "Proposed correction", [], "1")
    runs.cancel_run(ctx, project.id, view.id)
    with pytest.raises(AttemptFenceRejected):
        content.apply_segment_changes(ctx, run, commands, "Proposed correction", [], "1")


def test_user_edited_segment_is_locked(run_context, source_with_active_set):
    ctx, create = run_context
    src, cue = source_with_active_set
    ctx.db.connection().execute(
        "UPDATE segments SET user_edited_at=updated_at WHERE id=?", (cue.id,)
    )
    create(src)
    run = runs.claim(ctx.db)
    with pytest.raises(InvalidStateTransition, match="user-edited"):
        content.apply_segment_changes(
            ctx,
            run,
            [{"op": "delete", "id": cue.id}],
            "Should be blocked",
            [],
            "1",
        )
    assert get_source_video(ctx.db.connection(), src.id).editor_revision == src.editor_revision


def test_speech_plan_is_independent_and_stales_with_editor(run_context, source_with_active_set):
    ctx, create = run_context
    src, cue = source_with_active_set
    create(src)
    run = runs.claim(ctx.db)
    utterances = [
        {
            "id": "speaker-1",
            "segment_ids": [cue.id],
            "spoken_text": "Separate dialogue",
            "start_ms": 0,
            "end_ms": 1000,
            "voice_enabled": True,
        }
    ]
    first = content.save_speech_plan(ctx, run, utterances, "speech")
    assert first["revision"] == 1
    assert first["applied_revision"] == src.editor_revision
    assert content.save_speech_plan(ctx, run, utterances, "speech") == first
    assert (
        list_active_segments(ctx.db.connection(), src.active_extraction_id)[0].translated_text
        is None
    )
    assert content.get_speech_plan(ctx, run)["utterances"] == [
        {**u, "seed_variant": 0} for u in utterances
    ]
    with ctx.db.transaction() as tx:
        bump_editor_revision(tx, src.id)
    assert content.get_speech_plan(ctx, run)["stale"] is True


def test_first_ai_extraction_has_durable_artifact(run_context, make_source_video, project):
    ctx, create = run_context
    src = make_source_video(source_hash="a" * 64, duration_ms=1000)
    create(src)
    run = runs.claim(ctx.db)
    response = content.apply_segment_changes(
        ctx,
        run,
        [
            {
                "op": "create",
                "draft_id": "draft:1",
                "start_ms": 0,
                "end_ms": 900,
                "source_text": "字幕",
            }
        ],
        "Read source frames",
        ["frames:1"],
        "1",
    )
    updated = get_source_video(ctx.db.connection(), src.id)
    extraction = get_extraction(ctx.db.connection(), updated.active_extraction_id)
    assert extraction.status == "complete"
    assert extraction.model_name == "gemini-test"
    cue = list_active_segments(ctx.db.connection(), extraction.id)[0]
    assert cue.id == response["id_map"]["draft:1"]
    assert cue.user_edited_at is None
    assert (
        Path(project.root_path) / f".frameflow/ai/{src.id}/extraction-{extraction.id}.json"
    ).exists()


def test_recovery_delivers_committed_tool_receipt_after_lost_checkpoint(
    run_context, source_with_active_set, project
):
    import time

    from frameflow.ai.contracts import AITurn
    from frameflow.ai.coordinator import AICoordinator

    ctx, create = run_context
    source, cue = source_with_active_set
    view = create(source)
    run = runs.claim(ctx.db)
    commands = [{"op": "patch", "id": cue.id, "source_text": "Recovered"}]
    call = {"id": "provider-call", "name": "apply_segment_changes", "arguments": {}}
    with ctx.db.transaction() as tx:
        run = runs.update_step(
            tx,
            run,
            step="tool_inflight",
            turn_count=1,
            checkpoint={
                "calls": [call],
                "call_index": 0,
                "media_messages": [],
                "tool_failures": [],
                "messages": [{"role": "assistant", "tool_calls": [call]}],
            },
        )
    content.apply_segment_changes(
        ctx,
        run,
        commands,
        "Verified",
        [],
        runs.command_id_for(run),
    )
    ctx.db.connection().execute(
        "UPDATE ai_runs SET lease_until=? WHERE id=?",
        (time.time() - 1, view.id),
    )

    def generate(_ctx, _conn, messages, _tools, **_kwargs):
        assert messages[-1]["role"] == "tool"
        assert "applied_revision" in messages[-1]["content"]
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    coordinator = AICoordinator(
        ctx,
        generate=generate,
        dispatch=lambda *_: pytest.fail("Committed tool was re-executed"),
        definitions=list,
        check_completion=lambda *_: {"status": "pass"},
    )
    for _ in range(3):
        assert coordinator.process_once()
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    assert (
        get_source_video(ctx.db.connection(), source.id).editor_revision
        == source.editor_revision + 1
    )


def _user_edit(ctx, project, src, cue_id, text=None, **fields):
    from frameflow.api.schemas.editor import EditorSaveRequest
    from frameflow.domain.render import RenderSpecValue
    from frameflow.services.editor.save import save_editor_draft

    current = get_source_video(ctx.db.connection(), src.id)
    save_editor_draft(
        ctx.db,
        project=project,
        source_id=src.id,
        request=EditorSaveRequest(
            expected_editor_revision=current.editor_revision,
            expected_active_extraction_id=current.active_extraction_id,
            commands=[
                {"op": "patch", "id": cue_id, **({"source_text": text} if text else {}), **fields}
            ],
            render_spec=RenderSpecValue(),
        ),
    )
    return get_source_video(ctx.db.connection(), src.id)


def _two_cues(ctx, run, src):
    content.apply_segment_changes(
        ctx,
        run,
        [
            {
                "op": "create",
                "draft_id": "draft:1",
                "start_ms": 1000,
                "end_ms": 1900,
                "source_text": "B",
            },
        ],
        "Add second cue",
        [],
        "seed",
    )
    return list_active_segments(
        ctx.db.connection(), get_source_video(ctx.db.connection(), src.id).active_extraction_id
    )


def test_user_edited_cue_is_locked_for_next_run(run_context, source_with_active_set, project):
    ctx, create = run_context
    src, cue = source_with_active_set
    first = create(src)
    run = runs.claim(ctx.db)
    cues = _two_cues(ctx, run, src)
    other = next(row for row in cues if row.id != cue.id)
    runs.cancel_run(ctx, project.id, first.id)
    src = _user_edit(ctx, project, src, cue.id, "User wrote this")
    edited = next(
        row
        for row in list_active_segments(ctx.db.connection(), src.active_extraction_id)
        if row.id == cue.id
    )
    assert edited.user_edited_at is not None
    create(src)
    run2 = runs.claim(ctx.db)
    with pytest.raises(
        InvalidStateTransition,
        # T3: cite the ids and raw ordinals the model sees in get_source_context.
        match=rf"Segments {cue.id} \(ordinal {edited.ordinal}\) were edited",
    ) as err:
        content.apply_segment_changes(
            ctx,
            run2,
            [
                {"op": "patch", "id": cue.id, "source_text": "AI overwrite"},
                {"op": "patch", "id": other.id, "source_text": "AI other"},
            ],
            "Try both",
            [],
            "1",
        )
    assert err.value.details["segment_ids"] == [cue.id]
    texts = {
        row.id: row.source_text
        for row in list_active_segments(ctx.db.connection(), src.active_extraction_id)
    }
    assert texts[cue.id] == "User wrote this" and texts[other.id] == "B"
    content.apply_segment_changes(
        ctx,
        run2,
        [{"op": "patch", "id": other.id, "source_text": "AI other"}],
        "Without locked cue",
        [],
        "2",
    )
    after = {
        row.id: row.source_text
        for row in list_active_segments(ctx.db.connection(), src.active_extraction_id)
    }
    assert after[other.id] == "AI other" and after[cue.id] == "User wrote this"


def test_allow_user_edits_opt_in(run_context, source_with_active_set, project):
    ctx, create = run_context
    src, cue = source_with_active_set
    first = create(src)
    run = runs.claim(ctx.db)
    cues = _two_cues(ctx, run, src)
    other = next(row for row in cues if row.id != cue.id)
    runs.cancel_run(ctx, project.id, first.id)
    src = _user_edit(ctx, project, src, cue.id, "User wrote this")
    with ctx.db.transaction() as tx:
        tx.conn.execute("UPDATE segments SET review_status='approved' WHERE id=?", (other.id,))
    create(src, goal="Polish tone. allow_user_edits")
    run2 = runs.claim(ctx.db)
    with pytest.raises(InvalidStateTransition):
        content.apply_segment_changes(
            ctx,
            run2,
            [{"op": "patch", "id": other.id, "source_text": "AI other"}],
            "Approved stays locked",
            [],
            "1",
        )
    content.apply_segment_changes(
        ctx,
        run2,
        [{"op": "patch", "id": cue.id, "source_text": "AI polish"}],
        "Opt-in edit",
        [],
        "2",
    )
    texts = {
        row.id: row.source_text
        for row in list_active_segments(ctx.db.connection(), src.active_extraction_id)
    }
    assert texts[cue.id] == "AI polish"


@pytest.mark.parametrize("lock", ["approved", "user_edited"])
def test_ai_fills_a_missing_translation_but_keeps_the_locked_source(
    run_context, source_with_active_set, project, lock
):
    """Approving (or correcting) an extraction before it is translated must not stop the run."""
    ctx, create = run_context
    src, cue = source_with_active_set
    column = "review_status='approved'" if lock == "approved" else "user_edited_at=updated_at"
    with ctx.db.transaction() as tx:
        tx.conn.execute(f"UPDATE segments SET {column} WHERE id=?", (cue.id,))
    view = create(src)
    run = runs.claim(ctx.db)

    def change(command_id, *commands):
        applied = content.apply_segment_changes(
            ctx, run, [dict(c) for c in commands], "Translate", [], command_id
        )
        run["expected_editor_revision"] = applied["applied_revision"]
        return applied

    patch = {"op": "patch", "id": cue.id, "translated_text": "Xin chào"}
    for n, blocked in enumerate(
        (
            {**patch, "source_text": "Khác"},
            {**patch, "end_ms": cue.end_ms - 100},
            {**patch, "voice_enabled": False},
            {"op": "patch", "id": cue.id, "translated_text": "  "},
            {"op": "delete", "id": cue.id},
        )
    ):
        with pytest.raises(InvalidStateTransition, match="translated_text"):
            change(f"blocked-{n}", blocked)
    change("fill", patch)
    after = list_active_segments(ctx.db.connection(), src.active_extraction_id)[0]
    assert (after.translated_text, after.translation_status) == ("Xin chào", "complete")
    assert (after.source_text, after.start_ms, after.end_ms) == (
        cue.source_text,
        cue.start_ms,
        cue.end_ms,
    )
    # The owner has not seen this translation, so the cue no longer counts as approved. It is
    # not "edited" either: that status (and user_edited_at) only ever comes from the user.
    assert after.review_status == "untouched"
    if lock == "approved":
        assert after.user_edited_at is None

    # The source stays locked afterwards, while the AI can still improve its own translation.
    for n, blocked in enumerate(
        (
            {"op": "patch", "id": cue.id, "source_text": "Khác"},
            {"op": "patch", "id": cue.id, "end_ms": cue.end_ms - 100},
            {"op": "delete", "id": cue.id},
        )
    ):
        with pytest.raises(InvalidStateTransition):
            change(f"still-blocked-{n}", blocked)
    change("improve", {**patch, "translated_text": "Chào bạn"})

    # A later run keeps both rules, until the owner approves the translation.
    runs.cancel_run(ctx, project.id, view.id)
    view = create(get_source_video(ctx.db.connection(), src.id))
    run = runs.claim(ctx.db)
    with pytest.raises(InvalidStateTransition):
        change("next-run", {"op": "delete", "id": cue.id})
    change("next-run-improve", {**patch, "translated_text": "Chào các bạn"})
    runs.cancel_run(ctx, project.id, view.id)
    create(_user_edit(ctx, project, src, cue.id, review_status="approved"))
    run = runs.claim(ctx.db)
    with pytest.raises(InvalidStateTransition):
        change("after-approval", {**patch, "translated_text": "Xin chào nhé"})


@pytest.mark.parametrize("last", ["Chào bạn", "Xin chào"])  # the latter: back to the AI's words
@pytest.mark.parametrize("lock", ["approved", "user_edited"])
def test_an_owner_edit_takes_over_the_translation_the_ai_filled_in(
    run_context, source_with_active_set, project, lock, last
):
    ctx, create = run_context
    src, cue = source_with_active_set
    column = (
        "review_status='approved'"
        if lock == "approved"
        else "user_edited_at='2026-01-01T00:00:00.000Z'"
    )
    with ctx.db.transaction() as tx:
        tx.conn.execute(f"UPDATE segments SET {column} WHERE id=?", (cue.id,))
    view = create(src)

    def patch(command_id, **fields):
        command = {"op": "patch", "id": cue.id, **fields}
        run = runs.claim(ctx.db)
        return content.apply_segment_changes(ctx, run, [command], "Translate", [], command_id)

    patch("fill", translated_text="Xin chào")
    runs.cancel_run(ctx, project.id, view.id)
    _user_edit(ctx, project, src, cue.id, translated_text="Chào cả nhà")
    view = create(_user_edit(ctx, project, src, cue.id, translated_text=last))
    with pytest.raises(InvalidStateTransition):
        patch("overwrite", translated_text="Xin chào nhé")
    runs.cancel_run(ctx, project.id, view.id)

    # The owner's edit replaced what was approved, so the documented opt-in covers the cue again.
    create(get_source_video(ctx.db.connection(), src.id), goal="Polish tone. allow_user_edits")
    patch("opt-in", source_text="您好", translated_text="Xin chào nhé")
    after = list_active_segments(ctx.db.connection(), src.active_extraction_id)[0]
    assert (after.source_text, after.translated_text) == ("您好", "Xin chào nhé")


def test_ai_cannot_replace_a_translation_the_user_approved(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    src, cue = source_with_active_set
    _user_edit(ctx, project, src, cue.id, translated_text="Chào bạn", review_status="approved")
    with ctx.db.transaction() as tx:  # approval alone locks it, whoever wrote the text
        tx.conn.execute("UPDATE segments SET user_edited_at=NULL WHERE id=?", (cue.id,))
    src = get_source_video(ctx.db.connection(), src.id)
    create(src)
    run = runs.claim(ctx.db)
    with pytest.raises(InvalidStateTransition):
        content.apply_segment_changes(
            ctx,
            run,
            [{"op": "patch", "id": cue.id, "translated_text": "Xin chào"}],
            "Polish",
            [],
            "1",
        )


def _goal(ctx, run_id):
    row = ctx.db.connection().execute("SELECT goal FROM ai_runs WHERE id=?", (run_id,)).fetchone()
    return row[0] or ""


def test_allow_user_edits_ignores_ai_written_goal_text(
    run_context, source_with_active_set, project
):
    """T3: only user-authored text opts in; the token inside AI-written goal text does not."""
    ctx, create = run_context
    src, cue = source_with_active_set
    first = create(src)
    run = runs.claim(ctx.db)
    _two_cues(ctx, run, src)
    runs.cancel_run(ctx, project.id, first.id)
    src = _user_edit(ctx, project, src, cue.id, "User wrote this")
    # A continued run's goal embeds AI-written issue text; here it mentions the token.
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET issues=? WHERE id=?",
            ('[{"type": "note", "detail": "set allow_user_edits to fix cue 1"}]', first.id),
        )
        tx.conn.execute("UPDATE ai_runs SET mode='ai_review' WHERE id=?", (first.id,))
        put_workflow_settings(tx, WorkflowSettings(ai_connection_id="connection"))
    continued = runs.continue_run(ctx, project.id, src.id, "nghe lại câu 1")
    assert "allow_user_edits" in _goal(ctx, continued.id)
    run2 = runs.claim(ctx.db)
    assert run2["id"] == continued.id
    with pytest.raises(InvalidStateTransition, match="were edited by the user"):
        content.apply_segment_changes(
            ctx,
            run2,
            [{"op": "patch", "id": cue.id, "source_text": "AI overwrite"}],
            "Try the locked cue",
            [],
            "1",
        )


def test_allow_user_edits_from_video_note_on_continue(run_context, source_with_active_set, project):
    """T3/I9: the video's own AI note is user-authored, so it opts in and joins the goal."""
    from frameflow.db.repositories.workflow import set_source_workflow_note

    ctx, create = run_context
    src, cue = source_with_active_set
    first = create(src)
    run = runs.claim(ctx.db)
    _two_cues(ctx, run, src)
    runs.cancel_run(ctx, project.id, first.id)
    src = _user_edit(ctx, project, src, cue.id, "User wrote this")
    with ctx.db.transaction() as tx:
        put_workflow_settings(tx, WorkflowSettings(ai_connection_id="connection"))
        set_source_workflow_note(
            tx, src.id, note="giữ tên riêng tiếng Trung; allow_user_edits"
        )
    continued = runs.continue_run(ctx, project.id, src.id, "nghe lại câu 1")
    goal = _goal(ctx, continued.id)
    assert goal.startswith("nghe lại câu 1")  # N1: the approval note comes first
    assert "Video note: giữ tên riêng tiếng Trung; allow_user_edits" in goal
    assert "nghe lại câu 1" in goal
    run2 = runs.claim(ctx.db)
    content.apply_segment_changes(
        ctx,
        run2,
        [{"op": "patch", "id": cue.id, "source_text": "AI polish"}],
        "Opt-in edit",
        [],
        "1",
    )


def test_invalid_segment_commands_say_which_field_to_fix(run_context, source_with_active_set):
    """The AI can only repair what the error names: a bare "invalid commands" made it resend
    the same draft_id twice and stop the run."""
    from frameflow.ai import tools
    from frameflow.ai.content import _COMMANDS

    ctx, create = run_context
    src, cue = source_with_active_set
    create(src)
    run = dict(runs.claim(ctx.db), command_id="bad-1")
    commands = [
        {"op": "patch", "id": cue.id, "source_text": "您好"},
        {
            "op": "create",
            "draft_id": "draft_latte",
            "start_ms": 0,
            "end_ms": 900,
            "source_text": "拿铁",
            "translated_text": "Latte",
        },
    ]
    result = tools.dispatch_tool(
        ctx,
        run,
        "apply_segment_changes",
        {"commands": commands, "reason": "fix", "evidence_ids": ["frame-1"]},
    )
    assert result["status"] == "error"
    detail = result["issues"][0]["detail"]
    assert "commands[1]" in detail and "draft_id" in detail and "draft:" in detail

    # The schema example the AI copies from must itself be valid.
    state = tools.dispatch_tool(ctx, run, "get_source_context", {})
    example = state["command_schema"]["create"]
    _COMMANDS.validate_python([example])


def test_unknown_segment_reference_explains_the_failed_command_to_ai(run_context, source_with_active_set):
    from frameflow.ai import tools
    from frameflow.domain.types import new_id

    ctx, create = run_context
    source, _ = source_with_active_set
    create(source)
    run = dict(runs.claim(ctx.db), command_id="unknown-reference")
    unknown = new_id()
    result = tools.dispatch_tool(ctx, run, "apply_segment_changes", {
        "commands": [{"op": "patch", "id": unknown, "translated_text": "Bản dịch"}],
        "reason": "Repair translation", "evidence_ids": [],
    })
    assert result["status"] == "error"
    issue = result["issues"][0]
    assert "commands[0].id" in issue["field_errors"]
    assert unknown in issue["detail"]
    assert "get_source_context" in issue["detail"]


def test_speech_plan_reports_unknown_and_uncovered_segments(run_context, source_with_active_set):
    from frameflow.ai import tools
    from frameflow.domain.types import new_id

    ctx, create = run_context
    source, cue = source_with_active_set
    create(source)
    run = dict(runs.claim(ctx.db), command_id="stale-speech-plan")
    unknown = new_id()
    result = tools.dispatch_tool(ctx, run, "save_speech_plan", {"utterances": [{
        "id": "utterance", "segment_ids": [unknown], "spoken_text": "Xin chào",
        "start_ms": 0, "end_ms": 1000, "voice_enabled": True,
    }]})
    assert result["status"] == "error"
    assert result["issues"][0]["details"]["unknown_segment_ids"] == [unknown]
    assert result["issues"][0]["details"]["missing_segment_ids"] == [cue.id]
    assert "get_source_context" in result["issues"][0]["detail"]


def test_cues_that_are_not_ready_are_reported_when_edited_and_planned(
    run_context, source_with_active_set
):
    """The model learns it before it makes voices, not from the gate after the preview."""
    from frameflow.ai import tools

    ctx, create = run_context
    source, cue = source_with_active_set
    create(source)
    run = runs.claim(ctx.db)

    def call(command_id, name, **arguments):
        run["command_id"] = command_id
        result = tools.dispatch_tool(ctx, run, name, arguments)
        assert result["status"] == "ok", result
        run["expected_editor_revision"] = result["applied_revision"]
        return result

    def patch(command_id, **fields):
        return call(
            command_id, "apply_segment_changes", reason="Fix", evidence_ids=[],
            commands=[{"op": "patch", "id": cue.id, **fields}],
        )

    assert "subtitle_problems" not in patch("c1", translated_text="Dịch")
    # New source text leaves the old translation behind.
    changed = patch("c2", source_text="新的字幕")
    problems = [{"segment_id": cue.id, "problem": "translation is stale"}]
    assert changed["subtitle_problems"] == problems and changed["subtitle_problem_count"] == 1
    utterance = {
        "id": "u1", "segment_ids": [cue.id], "spoken_text": "một", "start_ms": cue.start_ms,
        "end_ms": cue.end_ms, "voice_enabled": True,
    }
    assert call("c3", "save_speech_plan", utterances=[utterance])["subtitle_problems"] == problems
    assert tools.source_context(ctx, run)["subtitle_problems"] == problems
    gate = {i["type"]: i for i in tools.check_completion(ctx, run)["issues"]}
    assert gate["translation_incomplete"]["segment_ids"] == [cue.id]
    assert "subtitle_problems" not in patch("c4", translated_text="Dịch mới")
