from pathlib import Path

import pytest
from frameflow.ai import content, runs
from frameflow.db.editor_revision import bump_editor_revision
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video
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
    assert content.get_speech_plan(ctx, run)["utterances"] == utterances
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
