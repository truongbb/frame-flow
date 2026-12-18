import time

import pytest
from frameflow.ai import runs
from frameflow.ai.contracts import AITurn
from frameflow.ai.coordinator import AICoordinator
from frameflow.api.context import AppContext
from frameflow.api.schemas.ai_runs import AIRunCreate
from frameflow.config import SidecarSettings
from frameflow.errors import (
    ErrorCode,
    FrameFlowError,
    InvalidStateTransition,
    NotFound,
    RevisionConflict,
)
from frameflow.security.keystore import MemoryKeyStore


@pytest.fixture
def run_context(app_db, app_data_dir, publisher, frozen_clock, project):
    ctx = AppContext(
        settings=SidecarSettings(app_data_dir, "t" * 32, ()),
        db=app_db,
        publisher=publisher,
        clock=frozen_clock,
        probes=None,
        keystore=MemoryKeyStore(),
    )
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_connections (id,label,provider,protocol,base_url,model,"
            "timeout_s,revision,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "connection",
                "Gemini",
                "gemini",
                "gemini_native",
                "https://example.com/v1beta",
                "gemini-test",
                20,
                1,
                tx.now_iso,
            ),
        )

    def create(source, **kwargs):
        return runs.create_run(
            ctx,
            project.id,
            source.id,
            AIRunCreate(
                connection_id="connection",
                expected_editor_revision=source.editor_revision,
                **kwargs,
            ),
        )

    return ctx, create


def _drain(coordinator):
    for _ in range(100):
        if not coordinator.process_once():
            return
    pytest.fail("run did not reach a pause or terminal state")


def _coordinator(ctx, generate, dispatch=None, gate=lambda *_: {"status": "pass"}):
    return AICoordinator(
        ctx,
        generate=generate,
        dispatch=dispatch,
        definitions=list,
        initial_context=lambda *_: [{"role": "user", "content": "Correct subtitles"}],
        check_completion=gate,
    )


def test_tool_results_media_repair_and_completion(run_context, source_with_active_set, project):
    ctx, create = run_context
    source, _ = source_with_active_set
    view = create(source)
    calls = []
    outcomes = []

    def generate(_ctx, _conn, messages, _tools, expected_revision):
        assert expected_revision == 1
        calls.append(list(messages))
        if len(calls) == 2:
            assert calls[-1][-2]["role"] == "tool"
            assert calls[-1][-1]["content"][1]["type"] == "image"
        if len(calls) == 3:
            assert "too_fast" in messages[-1]["content"]
        if len(calls) in {2, 4}:
            return AITurn({"role": "assistant", "content": "Finished"}, [], {"input_tokens": 5})
        tool = "evidence" if len(calls) == 1 else "repair_voice"
        call = {"id": "same-provider-id", "name": tool, "arguments": {}}
        return AITurn({"role": "assistant", "tool_calls": [call]}, [call], {"input_tokens": 10})

    def dispatch(_ctx, run, tool, _args):
        outcomes.append((tool, run["command_id"]))
        if tool == "evidence":
            return {
                "status": "ok",
                "media": [{"type": "image", "mime_type": "image/png", "data_base64": "YQ=="}],
            }
        return {"status": "ok", "artifacts": ["fake-repaired-audio"]}

    def gate(*_):
        if outcomes[-1][0] == "evidence":
            return {"status": "fail", "issues": [{"code": "too_fast"}]}
        return {"status": "pass"}

    _drain(_coordinator(ctx, generate, dispatch, gate))
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed"
    assert final.turn_count == 4 and final.repair_count == 1
    assert final.usage == {"input_tokens": 30}
    assert final.changes[0]["tool"] == "repair_voice"
    assert outcomes[0][1] != outcomes[1][1]


def test_gate_no_progress_and_model_text_cannot_complete(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    _drain(
        _coordinator(
            ctx,
            lambda *_args, **_kw: AITurn({"role": "assistant", "content": "Done"}, [], {}),
            gate=lambda *_: {"status": "incomplete", "issues": [{"code": "missing_preview"}]},
        )
    )
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "waiting_review"
    assert final.turn_count == 2
    assert final.repair_count == 1
    assert final.issues == [{"code": "missing_preview"}]


@pytest.mark.parametrize("from_crash", [True, False])
def test_unknown_outcome_never_automatically_replays(
    from_crash,
    run_context,
    source_with_active_set,
    project,
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    count = 0

    def generate(*_, **_kwargs):
        nonlocal count
        count += 1
        raise FrameFlowError(ErrorCode.PROVIDER_OUTCOME_UNKNOWN, "Unknown", status_code=503)

    worker = _coordinator(ctx, generate)
    assert worker.process_once()
    if from_crash:
        claimed = runs.claim(ctx.db)
        with ctx.db.transaction() as tx:
            runs.update_step(tx, claimed, step="request_inflight", turn_count=1)
            tx.conn.execute(
                "UPDATE ai_runs SET lease_until=? WHERE id=?", (time.time() - 1, view.id)
            )
    _drain(worker)
    assert count == int(not from_crash)
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "waiting_review" and final.step == "request_unknown"
    with pytest.raises(InvalidStateTransition, match="unknown outcome"):
        runs.resume_run(ctx, project.id, view.id)


def test_project_scope_concurrency_and_connection_pin(run_context, source_with_active_set, project):
    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    with pytest.raises(InvalidStateTransition):
        create(source)
    with pytest.raises(NotFound):
        runs.get_run(ctx, "another-project", view.id)
    ctx.db.connection().execute("UPDATE ai_connections SET revision=2")
    _drain(_coordinator(ctx, lambda *_args, **_kw: pytest.fail("Connection pin ignored")))
    assert runs.get_run(ctx, project.id, view.id).state == "waiting_review"
    with pytest.raises(RevisionConflict):
        runs.resume_run(ctx, project.id, view.id)
    assert runs.cancel_run(ctx, project.id, view.id).state == "cancelled"
    assert create(source).id != view.id


def test_media_job_does_not_block_coordinator(run_context, source_with_active_set, project):
    from frameflow.db.repositories.jobs import insert_job
    from frameflow.domain.job import Job
    from frameflow.domain.types import new_id

    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    job_id = new_id()
    with ctx.db.transaction() as tx:
        insert_job(
            tx,
            Job(
                id=job_id,
                project_id=project.id,
                source_video_id=source.id,
                kind="tts",
                state="queued",
                input_snapshot_hash="a" * 64,
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )

    ids = []

    def generate(_ctx, _conn, messages, _tools, **_kwargs):
        if messages[-1]["role"] == "tool":
            return AITurn({"role": "assistant", "content": "Done"}, [], {})
        call = {"id": "job", "name": "tts", "arguments": {}}
        return AITurn({"role": "assistant", "tool_calls": [call]}, [call], {})

    def dispatch(_ctx, run, *_):
        ids.append(run["command_id"])
        if not run["job_id"]:
            return {"status": "waiting_job", "job_id": job_id}
        assert run["job_id"] == job_id
        return {"status": "ok", "job_id": job_id}

    _drain(_coordinator(ctx, generate, dispatch))
    assert runs.get_run(ctx, project.id, view.id).state == "waiting_job"
    assert len(ids) == 1
    ctx.db.connection().execute("UPDATE jobs SET state='completed' WHERE id=?", (job_id,))
    _drain(_coordinator(ctx, generate, dispatch))
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    assert ids == [ids[0], ids[0]]


def test_quota_pause_restarts_checkpoint_after_explicit_resume(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    attempts = 0

    def generate(*_, **_kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise FrameFlowError(ErrorCode.PROVIDER_RATE_LIMITED, "Rate limited", status_code=429)
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    _drain(_coordinator(ctx, generate))
    assert attempts == 1
    assert runs.get_run(ctx, project.id, view.id).state == "waiting_quota"
    assert runs.resume_run(ctx, project.id, view.id).state == "queued"
    _drain(_coordinator(ctx, generate))
    assert attempts == 2
    assert runs.get_run(ctx, project.id, view.id).state == "completed"


def test_request_for_review_pauses_remaining_tools(run_context, source_with_active_set, project):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    calls = [
        {"id": "review", "name": "request_review", "arguments": {}},
        {"id": "later", "name": "mutate", "arguments": {}},
    ]

    def generate(*_, **_kwargs):
        return AITurn({"role": "assistant", "tool_calls": calls}, calls, {})

    def dispatch(_ctx, _run, name, _args):
        assert name == "request_review"
        return {"status": "waiting_review", "issues": [{"type": "needs_human"}]}

    def unexpected_gate(*_):
        pytest.fail("Explicit request for review advanced to final gate")

    _drain(_coordinator(ctx, generate, dispatch, unexpected_gate))
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "waiting_review"
    assert final.turn_count == 1
    assert final.repair_count == 0
    assert final.issues == [{"type": "needs_human"}]


def test_gate_can_pass_after_final_allowed_tool_turn(run_context, source_with_active_set, project):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=1)
    call = {"id": "final", "name": "finish_run", "arguments": {}}
    _drain(
        _coordinator(
            ctx,
            lambda *_args, **_kw: AITurn({"role": "assistant", "tool_calls": [call]}, [call], {}),
            lambda *_: {"status": "ok"},
        )
    )
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed"
    assert final.turn_count == 1
