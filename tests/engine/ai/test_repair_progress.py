import json

import pytest
from frameflow.ai import runs
from frameflow.ai.contracts import AITurn

from tests.engine.ai.test_runs import _coordinator, _drain

pytest_plugins = ("tests.engine.ai.test_runs",)


@pytest.mark.parametrize("progress", ["editor", "speech", "none"])
def test_review_failure_followed_by_repair_gets_a_fresh_review_turn(
    run_context, source_with_active_set, project, progress
):
    ctx, create = run_context
    source, _ = source_with_active_set
    view = create(source, max_turns=10, max_repairs=3)
    turns = []

    def generate(*_args, **_kwargs):
        turns.append(len(turns) + 1)
        names = {
            1: ["record_failed_review"],
            2: ["record_failed_review", "repair_speech"],
            3: ["record_passing_review"],
        }.get(len(turns), [])
        calls = [{"id": f"t{len(turns)}-{i}", "name": name, "arguments": {}}
                 for i, name in enumerate(names)]
        return AITurn({"role": "assistant", "tool_calls": calls}, calls, {})

    def dispatch(_ctx, run, name, _args):
        if name == "record_failed_review":
            return {"status": "error", "issues": [
                {"issue": "timing_overflow", "summary": "u4 exceeds its slot", "status": "open"}
            ]}
        if name == "repair_speech" and progress != "none":
            with ctx.db.transaction() as tx:
                runs.assert_run_write(tx, run)
                if progress == "editor":
                    tx.conn.execute("UPDATE source_videos SET editor_revision=editor_revision+1 WHERE id=?", (source.id,))
                    tx.conn.execute("UPDATE ai_runs SET expected_editor_revision=expected_editor_revision+1 WHERE id=?", (run["id"],))
                else:
                    tx.conn.execute(
                        "INSERT INTO ai_speech_plans VALUES (?, ?, ?, ?, ?, ?)",
                        (source.id, 1, run["expected_editor_revision"], run["id"], "[]", tx.now_iso),
                    )
            return {"status": "ok", "applied_revision": run["expected_editor_revision"] + (progress == "editor")}
        return {"status": "ok"}

    _drain(_coordinator(ctx, generate, dispatch))
    final = runs.get_run(ctx, project.id, view.id)
    if progress != "none":
        assert final.state == "completed", final.error_detail
        assert len(turns) == 4
        assert final.repair_count == 2
    else:
        # Later turns call nothing, so the gate passes: an unchanged repair no longer stops the run.
        assert final.state == "completed", final.error_detail
        assert len(turns) == 4 and final.repair_count == 2


def _pending(count, *, preview=True):
    issues = [
        {"type": "audio_review_required", "candidate_id": f"c{i}", "detail": "Listen."}
        for i in range(count)
    ]
    return issues + ([{"type": "preview_review_required", "detail": "Render."}] if preview else [])


def _review_run(ctx, gates):
    """Each turn reviews some clips, then answers in text, so the gate runs again."""
    turns = []

    def generate(*_args, **_kwargs):
        turns.append(1)
        return AITurn({"role": "assistant", "content": "Heard the next clips."}, [], {})

    def gate(*_):
        issues = gates[min(len(turns), len(gates)) - 1]
        return {"status": "incomplete", "issues": issues} if issues else {"status": "pass"}

    return turns, _coordinator(ctx, generate, gate=gate)


def test_reviewing_a_long_video_in_batches_never_spends_the_repair_budget(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=40, max_repairs=1)
    gates = [_pending(n) for n in (81, 73, 65, 43, 27, 11, 3)] + [_pending(0), []]
    turns, coordinator = _review_run(ctx, gates)

    _drain(coordinator)

    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed", final.error_detail
    assert len(turns) == len(gates)
    assert final.repair_count == 1  # only the first check, before any progress


@pytest.mark.parametrize(
    ("max_repairs", "turns_used", "reason"),
    [(3, 5, "exhausted its repair limit"), (50, 8, "did not resolve")],
)
def test_same_pending_clips_still_stop_the_run(
    run_context, source_with_active_set, project, max_repairs, turns_used, reason
):
    """Five more tries at most, and never more repairs than the user allowed."""
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=40, max_repairs=max_repairs)
    turns, coordinator = _review_run(ctx, [_pending(5), _pending(3), _pending(3)])

    _drain(coordinator)

    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "waiting_review"
    assert reason in final.error_detail
    assert len(turns) == turns_used


def test_swapping_one_pending_clip_for_another_is_a_repair(
    run_context, source_with_active_set, project
):
    """A regenerated clip has a new ID: work was redone, so it counts against the budget."""
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=40, max_repairs=1)
    other = [{"type": "audio_review_required", "candidate_id": "new", "detail": "Listen."}]
    _, coordinator = _review_run(ctx, [_pending(2, preview=False), other])

    _drain(coordinator)

    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "waiting_review"
    assert "exhausted its repair limit" in final.error_detail


@pytest.mark.parametrize("answer", ["text", "finish_run", "noted_tool"])
def test_run_paused_by_the_old_count_finishes_after_resume(
    run_context, source_with_active_set, project, answer
):
    """Resuming a run saved before pending checks were kept starts from its saved issues."""
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=40, max_repairs=2)
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET state='waiting_review', step='review_required', repair_count=2, "
            "checkpoint=?, issues=? WHERE id=?",
            (
                json.dumps({"messages": [{"role": "user", "content": "x"}]}),
                json.dumps(_pending(3)),
                view.id,
            ),
        )
    runs.resume_run(ctx, project.id, view.id)
    finished_on = 3 if answer == "noted_tool" else 2
    turns = []

    def generate(*_args, **_kwargs):
        turns.append(1)
        if answer == "text" or len(turns) > 1:
            return AITurn({"role": "assistant", "content": "Heard them."}, [], {})
        call = {"id": "t", "name": answer, "arguments": {}}
        return AITurn({"role": "assistant", "tool_calls": [call]}, [call], {})

    def gate(*_):
        issues = [] if len(turns) >= finished_on else _pending(1)
        return {"status": "incomplete" if issues else "pass", "issues": issues}

    def dispatch(*_):
        if answer == "noted_tool":  # its issues replace the saved ones
            return {"status": "ok", "issues": [{"type": "note", "detail": "x"}]}
        return {**gate(), "completion_status": "incomplete", "status": "error"}

    _drain(_coordinator(ctx, generate, dispatch, gate))

    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed", final.error_detail
    assert final.repair_count == 2


def test_finishing_early_after_progress_is_not_a_repair(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=40, max_repairs=1)
    gates = [_pending(5), _pending(3), _pending(1), []]
    turns = []

    def generate(*_args, **_kwargs):
        turns.append(1)
        call = {"id": f"t{len(turns)}", "name": "finish_run", "arguments": {}}
        return AITurn({"role": "assistant", "tool_calls": [call]}, [call], {})

    def gate(*_):
        issues = gates[len(turns) - 1]
        return {"status": "incomplete" if issues else "pass", "issues": issues}

    def dispatch(*_):
        report = gate()
        status = "ok" if report["status"] == "pass" else "error"
        return {**report, "completion_status": report["status"], "status": status}

    _drain(_coordinator(ctx, generate, dispatch, gate))

    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed", final.error_detail
    assert final.repair_count == 1


def test_a_finding_with_text_details_does_not_fail_the_run(
    run_context, source_with_active_set, project
):
    """Findings are the model's own objects: ``details`` can be anything, not only our dict."""
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=10, max_repairs=3)
    issue = {"type": "typo", "details": "Line 4 is misspelled"}
    turns, coordinator = _review_run(ctx, [[issue], []])

    _drain(coordinator)

    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed", final.error_detail
    assert len(turns) == 2


def test_only_the_latest_source_context_stays_in_the_conversation(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    create(source_with_active_set[0], max_turns=10, max_repairs=10)
    sent = []

    def generate(_connection, _key, messages, *_args, **_kwargs):
        sent.append(json.dumps(messages, ensure_ascii=False))
        return AITurn({"role": "assistant", "content": "Trying again."}, [], {})

    def gate(*_):
        if len(sent) > 3:
            return {"status": "pass"}
        details = {"recovery_action": "refresh_source_context"}
        return {"status": "incomplete", "issues": [{"type": f"rejected-{len(sent)}", "details": details}]}

    _drain(_coordinator(ctx, generate, gate=gate))

    assert [text.count("CURRENT SOURCE CONTEXT:") for text in sent] == [0, 1, 1, 1]
