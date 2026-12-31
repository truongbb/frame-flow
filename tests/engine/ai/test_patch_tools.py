"""Patch tools: change a few utterances or render fields without sending the whole object."""

import json

import pytest
from frameflow.ai import content, runs, tools
from frameflow.ai.prompts import workflow_prompt
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.errors import ValidationFailed

pytest_plugins = ("tests.engine.ai.test_runs",)

BOX = {"x": 0.05, "y": 0.8, "width": 0.9, "height": 0.15}


def _run(ctx, create, source, command_id="cmd-1"):
    create(source)
    return dict(runs.claim(ctx.db), command_id=command_id)


def _utterance(cue, **fields):
    return {
        "id": "u1",
        "segment_ids": [cue.id],
        "spoken_text": "Xin chào",
        "start_ms": cue.start_ms,
        "end_ms": cue.end_ms,
        "voice_enabled": True,
        "seed_variant": 0,
        **fields,
    }


def _plan(ctx, source_id):
    row = ctx.db.connection().execute(
        "SELECT revision, utterances FROM ai_speech_plans WHERE source_id=? "
        "ORDER BY revision DESC LIMIT 1",
        (source_id,),
    ).fetchone()
    return row["revision"], json.loads(row["utterances"])


# --- update_speech_utterances ---------------------------------------------------------------


def test_speech_patch_changes_only_the_given_utterance_and_bumps_the_revision(
    run_context, source_with_active_set
):
    ctx, create = run_context
    source, cue = source_with_active_set
    run = _run(ctx, create, source)
    content.save_speech_plan(ctx, run, [_utterance(cue)], "plan-1")
    assert _plan(ctx, source.id)[0] == 1

    result = tools.dispatch_tool(
        ctx,
        dict(run, command_id="patch-1"),
        "update_speech_utterances",
        {"changes": [{"id": "u1", "seed_variant": 1}]},
    )
    assert result["status"] == "ok", result
    assert result["revision"] == 2 and result["changed_ids"] == ["u1"]
    assert "utterances" not in result  # compact: not the whole plan
    revision, utterances = _plan(ctx, source.id)
    assert revision == 2
    assert utterances == [_utterance(cue, seed_variant=1)]  # everything else is as it was


def test_speech_patch_that_changes_nothing_keeps_the_revision(run_context, source_with_active_set):
    ctx, create = run_context
    source, cue = source_with_active_set
    run = _run(ctx, create, source)
    content.save_speech_plan(ctx, run, [_utterance(cue)], "plan-1")
    result = tools.dispatch_tool(
        ctx,
        dict(run, command_id="patch-same"),
        "update_speech_utterances",
        {"changes": [{"id": "u1", "spoken_text": "Xin chào"}]},
    )
    assert result["status"] == "ok" and result["revision"] == 1 and result["changed_ids"] == []


def test_speech_patch_refuses_unknown_ids_and_fields(run_context, source_with_active_set):
    ctx, create = run_context
    source, cue = source_with_active_set
    run = _run(ctx, create, source)
    content.save_speech_plan(ctx, run, [_utterance(cue)], "plan-1")
    unknown = tools.dispatch_tool(
        ctx,
        dict(run, command_id="patch-unknown"),
        "update_speech_utterances",
        {"changes": [{"id": "u1", "seed_variant": 2}, {"id": "ghost", "seed_variant": 1}]},
    )
    assert unknown["status"] == "error"
    issue = unknown["issues"][0]
    assert "ghost" in issue["detail"] and issue["details"]["unknown_utterance_ids"] == ["ghost"]
    assert _plan(ctx, source.id) == (1, [_utterance(cue)])  # nothing was applied
    with pytest.raises(ValidationFailed, match="not allowed"):
        content.update_speech_utterances(
            ctx, run, [{"id": "u1", "bogus": 1}], "patch-field"
        )
    with pytest.raises(ValidationFailed, match="at least one"):
        content.update_speech_utterances(ctx, run, [{"id": "u1"}], "patch-empty")


def test_a_non_object_change_is_a_validation_error_not_a_crash(
    run_context, source_with_active_set
):
    ctx, create = run_context
    source, cue = source_with_active_set
    run = _run(ctx, create, source)
    content.save_speech_plan(ctx, run, [_utterance(cue)], "plan-1")
    result = tools.dispatch_tool(
        ctx,
        dict(run, command_id="patch-bad"),
        "update_speech_utterances",
        {"changes": [{"id": "u1", "seed_variant": 2}, "u1", 7, None]},
    )
    assert result["status"] == "error"
    detail = result["issues"][0]["detail"]
    assert result["issues"][0]["type"] == "VALIDATION_FAILED"
    assert "#1" in detail and "#2" in detail and "#3" in detail and "not objects" in detail
    assert _plan(ctx, source.id) == (1, [_utterance(cue)])
    with pytest.raises(ValidationFailed, match="not objects"):
        content.update_speech_utterances(ctx, run, ["u1"], "patch-direct")


def test_speech_patch_keeps_the_save_checks(run_context, source_with_active_set):
    ctx, create = run_context
    source, cue = source_with_active_set
    run = _run(ctx, create, source)
    content.save_speech_plan(ctx, run, [_utterance(cue)], "plan-1")
    # The same validation as a full save: a voiced utterance cannot be empty.
    refused = tools.dispatch_tool(
        ctx,
        dict(run, command_id="patch-empty-text"),
        "update_speech_utterances",
        {"changes": [{"id": "u1", "spoken_text": ""}]},
    )
    assert refused["status"] == "error"
    # An out-of-range value is a validation error naming the field.
    bad = tools.dispatch_tool(
        ctx,
        dict(run, command_id="patch-range"),
        "update_speech_utterances",
        {"changes": [{"id": "u1", "end_ms": 0}]},
    )
    assert bad["status"] == "error" and "end_ms" in bad["issues"][0]["detail"]
    assert _plan(ctx, source.id)[0] == 1


def test_speech_patch_repeats_with_the_same_command_id(run_context, source_with_active_set):
    ctx, create = run_context
    source, cue = source_with_active_set
    run = _run(ctx, create, source)
    content.save_speech_plan(ctx, run, [_utterance(cue)], "plan-1")
    first = content.update_speech_utterances(
        ctx, run, [{"id": "u1", "seed_variant": 3}], "patch-replay"
    )
    again = content.update_speech_utterances(
        ctx, run, [{"id": "u1", "seed_variant": 3}], "patch-replay"
    )
    assert first == again and _plan(ctx, source.id)[0] == 2


# --- patch_render_spec ----------------------------------------------------------------------


def _layout(ctx, run, **style):
    result = tools.dispatch_tool(
        ctx,
        dict(run, command_id="layout"),
        "set_subtitle_layout",
        {"subtitle_box": BOX, "masks": [], "style": style or {"font_size_px": 36}, "reason": "Fresh"},
    )
    assert result["status"] == "ok", result


def test_render_patch_merges_into_the_current_spec(run_context, source_with_active_set):
    ctx, create = run_context
    source, _ = source_with_active_set
    run = _run(ctx, create, source)
    _layout(ctx, run)
    before = get_render_spec(ctx.db.connection(), source.id).value
    result = tools.dispatch_tool(
        ctx,
        dict(run, command_id="patch-style"),
        "patch_render_spec",
        {"patch": {"subtitle_style": {"font_size_px": 44}}, "reason": "Larger text"},
    )
    assert result["status"] == "ok", result
    assert result["changed_fields"] == ["subtitle_style.font_size_px"]
    after = get_render_spec(ctx.db.connection(), source.id).value
    assert after.subtitle_style.font_size_px == 44
    # Only that field moved: the rest of the style, the box and the masks are untouched.
    assert after.subtitle_style.model_copy(update={"font_size_px": 36}) == before.subtitle_style
    assert (after.subtitle_box, after.masks) == (before.subtitle_box, before.masks)


def test_render_patch_keeps_every_guard(run_context, source_with_active_set):
    ctx, create = run_context
    source, _ = source_with_active_set
    run = _run(ctx, create, source)
    _layout(ctx, run)
    saved = get_render_spec(ctx.db.connection(), source.id).value

    def patch(command_id, value):
        return tools.dispatch_tool(
            ctx,
            dict(run, command_id=command_id),
            "patch_render_spec",
            {"patch": value, "reason": "Fix the preview"},
        )

    cover = patch("p1", {"subtitle_cover": "follow"})
    assert cover["status"] == "error"
    assert "user's choice" in cover["issues"][0]["detail"]
    assert cover["issues"][0]["details"]["field"] == "subtitle_cover"
    box = patch("p2", {"subtitle_box": {"y": 0.2}})
    assert box["status"] == "error" and box["issues"][0]["details"]["field"] == "subtitle_box"
    logo = patch("p3", {"watermarks": [{"id": "x"}]})
    assert logo["status"] == "error"
    schema = patch("p4", {"subtitle_style": {"alignment": 99}})
    assert schema["status"] == "error" and "alignment" in schema["issues"][0]["detail"]
    assert patch("p5", {})["status"] == "error"
    assert get_render_spec(ctx.db.connection(), source.id).value == saved
    # The user's style fields still win over a patch.
    own = get_render_spec(ctx.db.connection(), source.id).value
    assert own.user_style_fields == saved.user_style_fields


# --- the loop guard -------------------------------------------------------------------------


def test_repeated_refusal_says_not_allowed_and_identical_calls_short_circuit(
    run_context, source_with_active_set, monkeypatch
):
    ctx, create = run_context
    source, _ = source_with_active_set
    run = _run(ctx, create, source)
    _layout(ctx, run)
    calls = []
    real = tools._update_render
    monkeypatch.setattr(
        tools, "_update_render", lambda *a, **k: calls.append(1) or real(*a, **k)
    )

    def attempt(value, reason="r"):
        return tools.dispatch_tool(
            ctx,
            dict(run, command_id="p"),
            "patch_render_spec",
            {"patch": value, "reason": reason},
        )

    first = attempt({"subtitle_cover": "follow"})
    assert first["status"] == "error" and "not allowed" not in first["issues"][0]["detail"]
    # The same refusal again (different call, same message): now it says not to retry.
    second = attempt({"subtitle_cover": "follow", "subtitle_style": {"font_size_px": 40}})
    detail = second["issues"][0]["detail"]
    assert "not allowed" in detail and "must not be retried" in detail
    assert "subtitle_cover" in detail and "request_review" in detail
    assert second["issues"][0]["details"]["must_not_retry"] is True
    assert len(calls) == 2
    # An identical call (even with another reason) is answered without running the tool.
    third = attempt({"subtitle_cover": "follow"}, reason="again, reworded")
    assert len(calls) == 2
    assert third["issues"][0]["type"] == "repeated_rejected_change"
    assert "subtitle_cover" in third["issues"][0]["detail"]
    assert "not allowed" in third["issues"][0]["detail"]
    # Asking the user clears the memory: after the pause the setting may have changed.
    paused = tools.dispatch_tool(
        ctx, dict(run, command_id="rr"), "request_review", {"reason": "Need subtitle_cover main"}
    )
    assert paused["status"] == "waiting_review"
    attempt({"subtitle_cover": "follow"})
    assert len(calls) == 3


def _attempt(ctx, run, patch, reason="Size"):
    return tools.dispatch_tool(
        ctx, dict(run, command_id="p"), "patch_render_spec", {"patch": patch, "reason": reason}
    )


def test_a_fixable_refusal_never_blocks_the_corrected_call(run_context, source_with_active_set):
    ctx, create = run_context
    source, _ = source_with_active_set
    run = _run(ctx, create, source)
    _layout(ctx, run)
    patch = {"subtitle_style": {"font_size_px": 40}}
    empty_reason = _attempt(ctx, run, patch, reason=" ")
    assert empty_reason["status"] == "error"
    # The same spec with a reason is a different, valid call: it must run and succeed.
    assert _attempt(ctx, run, patch)["status"] == "ok"


def test_different_fixable_errors_do_not_trigger_the_guard(run_context, source_with_active_set):
    ctx, create = run_context
    source, _ = source_with_active_set
    run = _run(ctx, create, source)
    _layout(ctx, run)
    for patch, reason in (
        ({}, "Empty"),
        ({"subtitle_style": {"alignment": 99}}, "Bad schema"),
        ({"subtitle_style": {"font_size_px": 40}}, ""),
        ({}, "Empty"),
        ({"subtitle_style": {"alignment": 99}}, "Bad schema"),
    ):
        result = _attempt(ctx, run, patch, reason=reason)
        assert result["status"] == "error"
        issue = result["issues"][0]
        assert issue["type"] != "repeated_rejected_change"
        assert "must not be retried" not in issue["detail"]
        assert "must_not_retry" not in (issue.get("details") or {})


def test_an_editor_revision_change_clears_a_user_owned_refusal(
    run_context, source_with_active_set, monkeypatch
):
    ctx, create = run_context
    source, _ = source_with_active_set
    run = _run(ctx, create, source)
    _layout(ctx, run)
    calls = []
    real = tools._update_render
    monkeypatch.setattr(
        tools, "_update_render", lambda *a, **k: calls.append(1) or real(*a, **k)
    )
    cover = {"subtitle_cover": "follow"}
    assert _attempt(ctx, run, cover)["status"] == "error"
    assert _attempt(ctx, run, cover)["issues"][0]["type"] == "repeated_rejected_change"
    assert len(calls) == 1
    # The user edits the video: the run is rebased onto the new revision.
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE source_videos SET editor_revision=editor_revision+1 WHERE id=?", (source.id,)
        )
        tx.conn.execute(
            "UPDATE ai_runs SET expected_editor_revision=expected_editor_revision+1 WHERE id=?",
            (run["id"],),
        )
    run["expected_editor_revision"] += 1
    again = _attempt(ctx, run, cover)
    assert len(calls) == 2  # asked the tool again instead of answering from memory
    assert again["issues"][0]["type"] != "repeated_rejected_change"
    assert "must not be retried" not in again["issues"][0]["detail"]


def test_a_successful_write_does_not_trip_the_guard(run_context, source_with_active_set):
    ctx, create = run_context
    source, _ = source_with_active_set
    run = _run(ctx, create, source)
    _layout(ctx, run)
    for command_id, size in (("a", 40), ("b", 42), ("a", 40)):
        result = tools.dispatch_tool(
            ctx,
            dict(run, command_id=command_id),
            "patch_render_spec",
            {"patch": {"subtitle_style": {"font_size_px": size}}, "reason": "Size"},
        )
        assert result["status"] == "ok", result


# --- definitions and prompt -----------------------------------------------------------------


def test_new_tools_are_defined_and_the_prompt_prefers_them():
    names = {d["name"] for d in tools.tool_definitions()}
    assert {"update_speech_utterances", "patch_render_spec"} <= names
    assert {"save_speech_plan", "update_render_spec"} <= names  # old tools keep working
    text = workflow_prompt()
    assert "patch_render_spec" in text and "update_speech_utterances" in text
    assert "request_review" in text and "subtitle_cover" in text
    assert "do not\ncall get_source_context after every write" in text


def test_a_bad_window_names_the_utterance_and_the_fix(run_context, source_with_active_set):
    ctx, create = run_context
    source, cue = source_with_active_set
    run = _run(ctx, create, source)
    past_end = (source.duration_ms or 10_000) + 5_000  # beyond the automatic trim
    with pytest.raises(ValidationFailed) as error:
        content.save_speech_plan(ctx, run, [_utterance(cue, end_ms=past_end)], "plan-bad")
    assert "u1" in error.value.message and "after the video ends" in error.value.message
    assert "update_speech_utterances" in error.value.message
    assert error.value.details["utterance_id"] == "u1"


def test_small_window_overlaps_are_settled_instead_of_failing():
    from types import SimpleNamespace  # noqa: F401  (models below are pydantic)

    from frameflow.ai.content import _UTTERANCES, _settle_windows

    items = _UTTERANCES.validate_python([
        {"id": "a", "segment_ids": ["s1"], "spoken_text": "x", "start_ms": 0, "end_ms": 1900,
         "voice_enabled": True},
        {"id": "b", "segment_ids": ["s2"], "spoken_text": "y", "start_ms": 1500, "end_ms": 9800,
         "voice_enabled": True},
    ])
    settled, notes = _settle_windows(list(items), 9000)
    assert [(u.start_ms, u.end_ms) for u in settled] == [(0, 1500), (1500, 9000)]
    assert len(notes) == 2
    big = _UTTERANCES.validate_python([
        {"id": "a", "segment_ids": ["s1"], "spoken_text": "x", "start_ms": 0, "end_ms": 5000,
         "voice_enabled": True},
        {"id": "b", "segment_ids": ["s2"], "spoken_text": "y", "start_ms": 1000, "end_ms": 6000,
         "voice_enabled": True},
    ])
    kept, notes = _settle_windows(list(big), None)
    assert kept[0].end_ms == 5000 and notes == []  # a large overlap is still the model's to fix


def _tool_result(issue):
    return {"role": "tool", "tool_call_id": "c1", "content": json.dumps({"status": "error", "issues": [issue]})}


def test_request_review_is_turned_back_once_after_a_fixable_refusal():
    run = {"id": "run-pushback", "checkpoint": {"messages": [
        {"role": "user", "content": "{}"},
        _tool_result({"type": "VALIDATION_FAILED", "detail": "Speech utterance u41 starts at 1 ms"}),
    ]}}
    first = tools._fixable_failure(run)
    assert first is not None and "u41" in first
    assert tools._fixable_failure(run) is None  # asked once: a second request_review is honoured


def test_request_review_is_honoured_for_a_user_owned_refusal_or_no_failure():
    owned = {"id": "run-owned", "checkpoint": {"messages": [_tool_result(
        {"type": "VALIDATION_FAILED", "detail": "x", "details": {"field": "subtitle_cover"}}
    )]}}
    assert tools._fixable_failure(owned) is None
    assert tools._fixable_failure({"id": "run-clean", "checkpoint": {"messages": []}}) is None


def test_an_open_validation_issue_from_the_previous_run_is_pushed_back_once():
    goal = json.dumps({"goal": "Open issues from the previous run:\n- type: VALIDATION_FAILED; "
                       "detail: Speech utterance time windows overlap or exceed the source\n\nPrevious run"})
    run = {"id": "run-carried", "checkpoint": {"messages": [{"role": "user", "content": goal}]}}
    assert "VALIDATION_FAILED" in (tools._fixable_failure(run) or "")
    assert tools._fixable_failure(run) is None


def test_request_review_dispatch_pushes_back_then_honours(run_context, source_with_active_set):
    ctx, create = run_context
    source, _cue = source_with_active_set
    run = _run(ctx, create, source)
    run["checkpoint"] = {"messages": [
        _tool_result({"type": "VALIDATION_FAILED", "detail": "Speech utterance u2 ends late"})
    ]}
    first = tools.dispatch_tool(ctx, run, "request_review", {"reason": "help"})
    # "ok" with advice: a pushback never costs a repair.
    assert first["status"] == "ok" and first["paused"] is False
    assert first["advice"][0]["type"] == "fix_before_asking"
    second = tools.dispatch_tool(ctx, run, "request_review", {"reason": "help"})
    assert second["status"] == "waiting_review"


def test_no_pushback_after_a_later_success_or_for_a_user_owned_carried_issue():
    fixed = {"id": "run-fixed", "checkpoint": {"messages": [
        _tool_result({"type": "VALIDATION_FAILED", "detail": "u2 ends late"}),
        {"role": "tool", "tool_call_id": "c2", "content": json.dumps({"status": "ok"})},
    ]}}
    assert tools._fixable_failure(fixed) is None
    goal = json.dumps({"goal": "Open issues from the previous run:\n- type: VALIDATION_FAILED; detail: "
                       "Refused field: subtitle_cover.; details: {'field': 'subtitle_cover', "
                       "'must_not_retry': True}\n\nPrevious run"})
    owned = {"id": "run-owned-carried", "checkpoint": {"messages": [{"role": "user", "content": goal}]}}
    assert tools._fixable_failure(owned) is None
