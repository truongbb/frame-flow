import json
import time
from datetime import UTC, datetime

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
from frameflow.services.source_view import latest_ai_run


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


class _Clock:
    """Controllable wall clock for the AI run claim and the coordinator's retry schedule."""

    def __init__(self) -> None:
        self.now = time.time()

    def time(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


_UNREACHABLE_DELAYS = (5, 15, 45, 120, 300)
_UNKNOWN_DELAYS = (5, 15, 45, 90, 180)


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr("frameflow.ai.runs.time", fake)
    monkeypatch.setattr("frameflow.ai.coordinator.time", fake)
    return fake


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


def test_large_media_batch_is_reviewed_in_small_durable_requests(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=20)
    blocks = [
        {"type": "audio", "mime_type": "audio/wav", "data_base64": chr(65 + i) * 1_280_000}
        for i in range(5)
    ] + [
        {"type": "image", "mime_type": "image/jpeg", "data_base64": chr(75 + i) * 160_000}
        for i in range(8)
    ]
    seen = []
    requests = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        media = [b for m in messages if isinstance(m.get("content"), list)
                 for b in m["content"] if b.get("type") != "text"]
        assert sum(len(b["data_base64"]) for b in media) <= 1_500_000
        seen.extend(b["data_base64"][0] for b in media)
        requests.append(json.loads(json.dumps(messages)))
        if not definitions:
            return AITurn({"role": "assistant", "content": f"Observed batch {len(requests)}."},
                          [], {"input_tokens": 2})
        assert len(seen) == len(blocks)
        assert any("Observed batch 1" in str(m.get("content")) for m in messages)
        return AITurn({"role": "assistant", "content": "Finished"}, [], {"input_tokens": 2})

    coordinator = AICoordinator(
        ctx, generate=generate, definitions=lambda: [{"name": "get_quality_report"}],
        initial_context=lambda *_: [{"role": "user", "content": [
            {"type": "text", "text": "Evidence for requested samples."}, *blocks,
        ]}], check_completion=lambda *_: {"status": "pass"},
    )
    _drain(coordinator)
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed"
    assert len(requests) > 1
    assert len(seen) == len(set(seen)) == len(blocks)
    assert final.usage == {"input_tokens": len(requests) * 2}
    checkpoint = json.loads(ctx.db.connection().execute(
        "SELECT checkpoint FROM ai_runs WHERE id=?", (view.id,)
    ).fetchone()[0])
    assert "data_base64" not in json.dumps(checkpoint["messages"])


def test_media_batch_retry_keeps_only_unprocessed_media(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    received = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        media = [b["data_base64"][0] for m in messages if isinstance(m.get("content"), list)
                 for b in m["content"] if b.get("type") == "audio"]
        received.append(media)
        if media == ["B"] and received.count(["B"]) == 1:
            raise FrameFlowError(ErrorCode.PROVIDER_OUTCOME_UNKNOWN, "Unknown", status_code=502)
        return AITurn({"role": "assistant", "content": "Observed sample."}, [], {})

    coordinator = AICoordinator(
        ctx, generate=generate, definitions=lambda: [{"name": "get_quality_report"}],
        initial_context=lambda *_: [{"role": "user", "content": [
            {"type": "audio", "mime_type": "audio/wav", "data_base64": c * 800_000}
            for c in "AB"
        ]}], check_completion=lambda *_: {"status": "pass"},
    )
    _drain(coordinator)
    waiting = runs.get_run(ctx, project.id, view.id)
    assert (waiting.state, waiting.step) == ("queued", "request")
    assert sorted(received) == [["A"], ["B"]]  # both chunks went out at the same time
    clock.advance(5)
    _drain(coordinator)
    assert sorted(received) == [["A"], ["B"], ["B"]]
    assert runs.get_run(ctx, project.id, view.id).state == "completed"


@pytest.mark.parametrize("response", ["empty", "tool_call", "too_long"])
def test_invalid_batch_observations_keep_media_and_never_execute_tools(
    response, run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    call = {"id": "unrequested", "name": "apply_segment_changes", "arguments": {}}

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        assert definitions == []
        content = "" if response == "empty" else "X" * 8001 if response == "too_long" else "Edit"
        return AITurn({"role": "assistant", "content": content},
                      [call] if response == "tool_call" else [], {"input_tokens": 1})

    def dispatch(*_args):
        pytest.fail("No tools may execute while evidence is only partially reviewed")

    coordinator = AICoordinator(
        ctx, generate=generate, dispatch=dispatch, definitions=list,
        initial_context=lambda *_: [{"role": "user", "content": [
            {"type": "audio", "mime_type": "audio/wav", "data_base64": c * 800_000}
            for c in "AB"
        ]}], check_completion=lambda *_: pytest.fail("Cannot complete a partial evidence batch"),
    )
    for delay in (0, 5, 15, 45, 90, 180):
        clock.advance(delay)
        _drain(coordinator)
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "waiting_review"
    # Both chunks of each of the six rounds were sent (and billed) at the same time; a round
    # is one turn, while every response is still accounted for in the usage.
    assert final.usage == {"input_tokens": 12}
    assert final.turn_count == 6
    assert final.retry_next_at is None
    checkpoint = json.loads(ctx.db.connection().execute(
        "SELECT checkpoint FROM ai_runs WHERE id=?", (view.id,)
    ).fetchone()[0])
    assert sum(len(b.get("data_base64", "")) for b in checkpoint["messages"][0]["content"]) == 1_600_000


def test_invalid_batch_observation_is_retried_without_tools_or_losing_media(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    seen: list[tuple[str, bool]] = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        assert definitions == []
        media = "".join(b["data_base64"][0] for m in messages if isinstance(m.get("content"), list)
                        for b in m["content"] if b.get("type") == "audio")
        recovering = any(
            "previous response for this evidence batch was invalid" in m.get("content", "")
            for m in messages if isinstance(m.get("content"), str)
        )
        seen.append((media, recovering))
        # Chunk "A" answers badly the first time only.
        invalid = media == "A" and ("A", False) not in seen[:-1]
        return AITurn(
            {"role": "assistant", "content": "" if invalid else f"Observed {media}."},
            [],
            {"input_tokens": 1},
        )

    def dispatch(*_args):
        pytest.fail("No tools may execute while evidence is only partially reviewed")

    coordinator = AICoordinator(
        ctx,
        generate=generate,
        dispatch=dispatch,
        definitions=list,
        initial_context=lambda *_: [{"role": "user", "content": [
            {"type": "audio", "mime_type": "audio/wav", "data_base64": c * 800_000}
            for c in "AB"
        ]}],
        check_completion=lambda *_: {"status": "pass"},
    )
    assert coordinator.process_once()  # initialize
    assert coordinator.process_once()  # chunk A is invalid, chunk B is saved
    paused = runs.get_run(ctx, project.id, view.id)
    assert paused.state == "queued"
    assert paused.retry_code == "MODEL_INVALID_RESPONSE"
    assert paused.turn_count == 1
    assert paused.usage == {"input_tokens": 2}
    checkpoint = json.loads(ctx.db.connection().execute(
        "SELECT checkpoint FROM ai_runs WHERE id=?", (view.id,)
    ).fetchone()[0])
    # Only the rejected chunk's media is still pending.
    assert sum(len(b.get("data_base64", "")) for b in checkpoint["messages"][0]["content"]) == 800_000
    assert [m["content"] for m in checkpoint["messages"] if m.get("evidence_batch_summary")] == [
        "[Evidence chunk 2 of 2] Observed B."
    ]
    clock.advance(5)
    _drain(coordinator)
    assert sorted(seen[:2]) == [("A", False), ("B", False)]
    # The rejected chunk is alone now: it goes out as the final batch, without the
    # observation-only notice (a tool turn must stay free to call tools).
    assert seen[2:] == [("A", False)]
    completed = runs.get_run(ctx, project.id, view.id)
    assert completed.state == "completed"
    assert completed.turn_count == 2
    assert completed.usage == {"input_tokens": 3}
    checkpoint = json.loads(ctx.db.connection().execute(
        "SELECT checkpoint FROM ai_runs WHERE id=?", (view.id,)
    ).fetchone()[0])
    assert "auto_retry" not in checkpoint
    assert "response_recovery_prompt" not in checkpoint


@pytest.mark.parametrize("fail_request", [False, True])
def test_request_metrics_correlate_run_and_redact_media_payload(
    run_context, source_with_active_set, project, caplog, fail_request,
):
    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    media = "SECRET-EVIDENCE" * 100
    caplog.set_level("INFO", logger="frameflow.ai.coordinator")

    def generate(*_args, **_kwargs):
        if fail_request:
            raise FrameFlowError(ErrorCode.PROVIDER_AUTH_FAILED, "SECRET-KEY", status_code=401)
        return AITurn({"role": "assistant", "content": "SECRET-RESPONSE"}, [], {})

    coordinator = AICoordinator(
        ctx, generate=generate, definitions=list,
        initial_context=lambda *_: [{"role": "user", "content": [
            {"type": "text", "text": "SECRET-PROMPT"},
            {"type": "audio", "mime_type": "audio/wav", "data_base64": media},
        ]}], check_completion=lambda *_: {"status": "pass"},
    )
    _drain(coordinator)
    assert f"run_id={view.id}" in caplog.text and f"source_id={source.id}" in caplog.text
    assert "turn=1" in caplog.text and "media_count=1" in caplog.text
    assert f"media_bytes={len(media)}" in caplog.text and "elapsed_ms=" in caplog.text
    assert f"status={'error' if fail_request else 'ok'}" in caplog.text
    assert "SECRET-" not in caplog.text


def test_response_received_malformed_model_turn_retries_without_replaying_tools(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    calls = 0

    def generate(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise FrameFlowError(
                ErrorCode.PROVIDER_OUTCOME_UNKNOWN,
                "The model returned an incomplete or unsupported response",
                status_code=502,
                details={"response_received": True, "auto_retry": True},
            )
        return AITurn({"role": "assistant", "content": "Ready."}, [], {})

    coordinator = _coordinator(ctx, generate)
    _drain(coordinator)
    queued = runs.get_run(ctx, project.id, view.id)
    assert (queued.state, queued.retry_code, queued.retry_attempt) == (
        "queued", "MODEL_INVALID_RESPONSE", 1
    )
    clock.advance(5)
    _drain(coordinator)
    assert calls == 2 and runs.get_run(ctx, project.id, view.id).state == "completed"


def test_invalid_batch_response_does_not_retry_past_the_model_turn_limit(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=1)
    calls = 0

    def generate(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return AITurn({"role": "assistant", "content": ""}, [], {"input_tokens": 1})

    coordinator = AICoordinator(
        ctx, generate=generate, definitions=list,
        initial_context=lambda *_: [{"role": "user", "content": [
            {"type": "audio", "mime_type": "audio/wav", "data_base64": c * 800_000}
            for c in "AB"
        ]}],
    )
    _drain(coordinator)
    clock.advance(600)
    _drain(coordinator)
    final = runs.get_run(ctx, project.id, view.id)
    assert (final.state, final.turn_count, calls) == ("waiting_review", 1, 2)
    assert final.retry_next_at is None


def test_oversized_single_sample_pauses_before_paying_for_a_request(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    coordinator = AICoordinator(
        ctx, generate=lambda *_args, **_kwargs: pytest.fail("Oversized media must not be sent"),
        definitions=list, initial_context=lambda *_: [{"role": "user", "content": [
            {"type": "image", "mime_type": "image/jpeg", "data_base64": "A" * 1_500_001},
        ]}],
    )
    _drain(coordinator)
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "waiting_review" and final.turn_count == 0
    assert "1.5 MB" in final.error_detail


def test_tool_results_media_repair_and_completion(run_context, source_with_active_set, project):
    ctx, create = run_context
    source, _ = source_with_active_set
    view = create(source)
    calls = []
    outcomes = []

    def generate(_ctx, _conn, messages, _tools, expected_revision, timeout_s):
        assert (expected_revision, timeout_s) == (1, 300)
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
    # The same unresolved check is retried within the run's own repair limit (3), not beyond it.
    assert final.turn_count == 4
    assert final.repair_count == final.max_repairs == 3
    assert "repair limit" in final.error_detail
    assert final.issues == [{"code": "missing_preview"}]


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


def test_resume_after_saved_setup_adopts_explicit_current_revision(
    run_context, source_with_active_set, project
):
    from frameflow.api.schemas.ai_runs import AIRunResume

    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    conn = ctx.db.connection()
    conn.execute("UPDATE ai_runs SET state='waiting_review', step='review_required' WHERE id=?", (view.id,))
    conn.execute("UPDATE source_videos SET editor_revision=editor_revision+1 WHERE id=?", (source.id,))
    before = dict(conn.execute("SELECT * FROM ai_runs WHERE id=?", (view.id,)).fetchone())
    revision = source.editor_revision + 1
    with pytest.raises(RevisionConflict):
        runs.resume_run(ctx, project.id, view.id)
    with pytest.raises(RevisionConflict):
        runs.resume_run(ctx, project.id, view.id, AIRunResume(expected_editor_revision=revision - 1))
    resumed = runs.resume_run(ctx, project.id, view.id, AIRunResume(expected_editor_revision=revision))
    after = dict(conn.execute("SELECT * FROM ai_runs WHERE id=?", (view.id,)).fetchone())
    assert resumed.state == "queued" and resumed.id == view.id
    assert after["expected_editor_revision"] == revision
    assert after["turn_count"] == before["turn_count"]
    assert after["changes"] == before["changes"]
    conn.execute("UPDATE ai_runs SET state='waiting_review', step='review_required' WHERE id=?", (view.id,))
    conn.execute("UPDATE ai_connections SET revision=revision+1")
    with pytest.raises(RevisionConflict, match="connection changed"):
        runs.resume_run(ctx, project.id, view.id, AIRunResume(expected_editor_revision=revision))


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
            raise FrameFlowError(
                ErrorCode.PROVIDER_RATE_LIMITED,
                "Rate limited",
                status_code=429,
                details={"auto_retry": False},  # HTTP 402: waiting does not help
            )
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    _drain(_coordinator(ctx, generate))
    assert attempts == 1
    assert runs.get_run(ctx, project.id, view.id).state == "waiting_quota"
    assert runs.resume_run(ctx, project.id, view.id).state == "queued"
    _drain(_coordinator(ctx, generate))
    assert attempts == 2
    assert runs.get_run(ctx, project.id, view.id).state == "completed"


def test_unreachable_ai_pauses_with_its_reason_and_resumes(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    offline = True

    def generate(*_, **_kwargs):
        if offline:
            raise FrameFlowError(
                ErrorCode.PROVIDER_UNREACHABLE,
                "Could not connect to the API endpoint",
                status_code=502,
            )
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    def reason():
        with ctx.db.transaction() as tx:
            summary = latest_ai_run(tx.conn, source.id, [])
        assert summary is not None
        return summary.error

    worker = _coordinator(ctx, generate)
    for delay in (*_UNREACHABLE_DELAYS, 0):
        _drain(worker)
        clock.advance(delay)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.step) == ("waiting_review", "connection_failed")
    assert reason() == "Could not connect to the API endpoint"

    offline = False
    runs.resume_run(ctx, project.id, view.id)
    assert reason() is None
    _drain(_coordinator(ctx, generate))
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
        return {
            "status": "waiting_review",
            "issues": [{"type": "owner_review", "detail": "Compare the generated voice pace."}],
        }

    def unexpected_gate(*_):
        pytest.fail("Explicit request for review advanced to final gate")

    _drain(_coordinator(ctx, generate, dispatch, unexpected_gate))
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "waiting_review"
    assert final.turn_count == 1
    assert final.repair_count == 0
    assert final.issues == [{"type": "owner_review", "detail": "Compare the generated voice pace."}]
    assert final.error_detail == "Compare the generated voice pace."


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


def test_extend_exhausted_run_preserves_work_and_resumes_model(
    run_context, source_with_active_set, project
):
    import json

    from frameflow.api.schemas.ai_runs import AIRunResume

    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=1)
    call = {"id": "saved", "name": "save", "arguments": {}}
    _drain(
        _coordinator(
            ctx,
            lambda *_a, **_k: AITurn({"role": "assistant", "tool_calls": [call]}, [call], {}),
            lambda *_: {"status": "ok", "artifacts": ["saved-audio"]},
            lambda *_: {"status": "incomplete", "issues": [{"code": "missing_preview"}]},
        )
    )
    before = runs._scoped(ctx.db.connection(), project.id, view.id)
    assert before["turn_count"] == 1
    resumed = runs.resume_run(ctx, project.id, view.id, AIRunResume(max_turns=40))
    after = runs._scoped(ctx.db.connection(), project.id, view.id)
    assert resumed.id == view.id and resumed.max_turns == 40
    assert resumed.turn_count == 1 and resumed.repair_count == before["repair_count"]
    assert resumed.changes == before["changes"]
    assert (
        after["checkpoint"]["messages"][: len(before["checkpoint"]["messages"])]
        == before["checkpoint"]["messages"]
    )
    assert after["step"] == "request"
    assert "repair_signature" not in after["checkpoint"]
    assert "40" in json.dumps(after["checkpoint"]["messages"][-1])
    _drain(
        _coordinator(
            ctx, lambda *_a, **_k: AITurn({"role": "assistant", "content": "Done"}, [], {})
        )
    )
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed" and final.turn_count == 2
    assert final.changes == before["changes"]


def test_resume_cannot_shrink_budget_or_extend_unknown_outcome(
    run_context, source_with_active_set, project
):
    from frameflow.api.schemas.ai_runs import AIRunResume

    ctx, create = run_context
    view = create(source_with_active_set[0])
    ctx.db.connection().execute(
        "UPDATE ai_runs SET state='waiting_review',step='request_unknown' WHERE id=?", (view.id,)
    )
    with pytest.raises(InvalidStateTransition, match="unknown outcome"):
        runs.resume_run(ctx, project.id, view.id, AIRunResume(max_turns=40))
    source = source_with_active_set[0]
    ctx.db.connection().execute(
        "UPDATE source_videos SET editor_revision=editor_revision+1 WHERE id=?", (source.id,)
    )
    current_revision = ctx.db.connection().execute(
        "SELECT editor_revision FROM source_videos WHERE id=?", (source.id,)
    ).fetchone()[0]
    resumed = runs.resume_run(
        ctx,
        project.id,
        view.id,
        AIRunResume(
            max_turns=40,
            max_repairs=5,
            request_timeout_s=300,
            retry_model_request=True,
            expected_editor_revision=current_revision,
        ),
    )
    assert resumed.state == "queued"
    assert runs._scoped(ctx.db.connection(), project.id, view.id)["expected_editor_revision"] == current_revision
    ctx.db.connection().execute(
        "UPDATE ai_runs SET state='waiting_review',step='review_required' WHERE id=?", (view.id,)
    )
    with pytest.raises(InvalidStateTransition, match="decrease"):
        runs.resume_run(ctx, project.id, view.id, AIRunResume(max_turns=10))
    assert runs.get_run(ctx, project.id, view.id).max_turns == 40


def test_evidence_guard_detects_regrouped_frames_with_few_new_samples():
    from frameflow.ai.coordinator import _repeated_evidence

    def frames(timestamps):
        return {"role": "assistant", "tool_calls": [
            {"name": "get_frames", "arguments": {"timestamps_ms": timestamps}}
        ]}

    messages = [frames([1000, 2000, 3000, 4000, 5000, 6000])]
    messages.append(frames([1000, 2000, 3000, 7000]))
    assert not _repeated_evidence(messages)
    messages.append(frames([4000, 5000, 6000, 8000]))
    assert _repeated_evidence(messages)

    # A saved edit starts a new evidence phase: old frame positions need a fresh review.
    messages.append({"role": "assistant", "tool_calls": [
        {"name": "apply_segment_changes", "arguments": {"commands": []}}
    ]})
    messages.extend([frames([1000, 2000, 3000]), frames([1000, 2000, 3000])])
    assert not _repeated_evidence(messages)


def test_evidence_guard_allows_new_coverage():
    from frameflow.ai.coordinator import _repeated_evidence

    messages = [{"role": "assistant", "tool_calls": [
        {"name": "get_frames", "arguments": {"timestamps_ms": [start, start + 1000]}}
    ]} for start in [0, 10000, 20000, 30000]]
    assert not _repeated_evidence(messages)


def test_repeated_evidence_stops_refetching_and_requests_saved_findings(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    fetched = []
    requests = []

    def generate(_ctx, _conn, messages, definitions, **_kw):
        requests.append(definitions)
        if len(requests) >= 4:
            assert [d["name"] for d in definitions] == ["request_review"]
            assert "repeated requests" in messages[-1]["content"].lower()
        call = {"id": "same", "name": "get_frames", "arguments": {"timestamps_ms": [1000]}}
        return AITurn({"role": "assistant", "tool_calls": [call]}, [call], {})

    worker = _coordinator(
        ctx,
        generate,
        lambda *_: fetched.append(1) or {"status": "ok", "frames": [{"evidence_id": "saved"}]},
    )
    worker.definitions = lambda: [
        {"name": "get_frames"},
        {"name": "get_audio_excerpt"},
        {"name": "request_review"},
    ]
    _drain(worker)
    final = runs.get_run(ctx, project.id, view.id)
    assert len(fetched) == 3
    # The model is told and gets the run's repairs to go on; nothing is fetched again.
    assert final.state == "waiting_review" and final.turn_count == 7
    assert final.repair_count == final.max_repairs == 3
    assert final.issues[0]["type"] == "repeated_evidence"


def test_one_model_turn_can_save_67_subtitles_in_one_tool_call(
    run_context, make_source_video, project
):
    from frameflow.ai.tools import dispatch_tool
    from frameflow.db.repositories.segments import list_active_segments
    from frameflow.db.repositories.sources import get_source_video

    ctx, create = run_context
    source = make_source_video(source_hash="b" * 64, duration_ms=67000)
    view = create(source, max_turns=1)
    commands = [
        {
            "op": "create",
            "draft_id": f"draft:{i}",
            "start_ms": i * 1000,
            "end_ms": (i + 1) * 1000,
            "source_text": f"源字幕 {i}",
            "translated_text": f"Bản dịch {i}",
        }
        for i in range(67)
    ]
    call = {
        "id": "batch",
        "name": "apply_segment_changes",
        "arguments": {
            "commands": commands,
            "reason": "Translate the whole scene",
            "evidence_ids": [],
        },
    }
    _drain(
        _coordinator(
            ctx,
            lambda *_a, **_k: AITurn({"role": "assistant", "tool_calls": [call]}, [call], {}),
            dispatch_tool,
        )
    )
    final = runs.get_run(ctx, project.id, view.id)
    saved = get_source_video(ctx.db.connection(), source.id)
    cues = list_active_segments(ctx.db.connection(), saved.active_extraction_id)
    assert final.state == "completed" and final.turn_count == 1, (final.error_detail, final.issues)
    assert len(cues) == 67
    assert {cue.translated_text for cue in cues} == {f"Bản dịch {i}" for i in range(67)}
    assert (
        ctx.db.connection().execute("SELECT count(*) FROM ai_content_revisions").fetchone()[0] == 1
    )


def test_explicit_model_retry_preserves_progress_and_timeout(
    run_context, source_with_active_set, project, clock
):
    from frameflow.api.schemas.ai_runs import AIRunResume

    ctx, create = run_context
    view = create(source_with_active_set[0])

    def unknown(*_a, **_k):
        raise FrameFlowError(ErrorCode.PROVIDER_OUTCOME_UNKNOWN, "Unknown", status_code=503)

    for delay in (*_UNKNOWN_DELAYS, 0):
        _drain(_coordinator(ctx, unknown))
        clock.advance(delay)
    assert runs.get_run(ctx, project.id, view.id).step == "request_unknown"
    resumed = runs.resume_run(
        ctx,
        project.id,
        view.id,
        AIRunResume(
            max_turns=40,
            retry_model_request=True,
            request_timeout_s=300,
        ),
    )
    assert resumed.turn_count == 6 and resumed.request_timeout_s == 300

    def generate(_ctx, _conn, messages, _tools, **kwargs):
        assert kwargs["timeout_s"] == 300
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    _drain(_coordinator(ctx, generate))
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    ctx.db.connection().execute(
        "UPDATE ai_runs SET state='waiting_review',step='tool_unknown' WHERE id=?", (view.id,)
    )
    with pytest.raises(InvalidStateTransition, match="unknown outcome"):
        runs.resume_run(ctx, project.id, view.id, AIRunResume(retry_model_request=True))


def test_explicit_resume_gives_model_a_chance_to_fix_a_repeated_review_issue(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    incomplete = lambda *_: {"status": "incomplete", "issues": [{"code": "stale_evidence"}]}
    _drain(
        _coordinator(
            ctx,
            lambda *_a, **_k: AITurn({"role": "assistant", "content": "Done"}, [], {}),
            gate=incomplete,
        )
    )
    before = runs.get_run(ctx, project.id, view.id)
    assert before.state == "waiting_review" and before.turn_count < before.max_turns
    resumed = runs.resume_run(ctx, project.id, view.id)
    assert resumed.step == "request"
    assert resumed.repair_count == before.repair_count
    _drain(
        _coordinator(
            ctx, lambda *_a, **_k: AITurn({"role": "assistant", "content": "Fixed"}, [], {})
        )
    )
    assert runs.get_run(ctx, project.id, view.id).state == "completed"


def test_a_full_media_turn_defers_evidence_without_spending_a_repair(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    clip = {"type": "audio", "mime_type": "audio/mpeg", "data_base64": "A" * 1_400_000}
    calls = [{"id": f"a{i}", "name": "get_audio_excerpt", "arguments": {"i": i}} for i in range(12)]
    answers = []

    def generate(_ctx, _conn, messages, *_a, **_k):
        if not answers:
            answers.append(1)
            return AITurn({"role": "assistant", "tool_calls": calls}, calls, {})
        answers.append({m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"})
        return AITurn({"role": "assistant", "content": "Heard."}, [], {})

    _drain(_coordinator(ctx, generate, lambda _c, run, _n, args: {
        "status": "ok", "evidence_id": f"e{args['i']}", "media": [clip]
    }))
    final = runs.get_run(ctx, project.id, view.id)
    assert (final.state, final.repair_count) == ("completed", 0)
    results = answers[1]
    assert [results[f"a{i}"]["status"] for i in range(12)] == ["ok"] * 10 + ["skipped"] * 2
    assert "evidence_id" not in results["a11"]  # it cannot be reviewed without being heard


def test_extra_tool_calls_are_deferred_not_discarded(run_context, source_with_active_set, project):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=2)
    turns = []
    executed = []
    first = [{"id": f"f{i}", "name": "get_frames", "arguments": {"i": i}} for i in range(35)]
    done = {"id": "done", "name": "finish_run", "arguments": {}}

    def generate(_ctx, _conn, messages, *_a, **_k):
        turns.append([dict(m) for m in messages])
        calls = first if len(turns) == 1 else [done]
        return AITurn({"role": "assistant", "tool_calls": calls}, calls, {})

    def dispatch(_ctx, _run, name, args):
        executed.append((name, args.get("i")))
        return {"status": "ok"}

    _drain(_coordinator(ctx, generate, dispatch))
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed"
    assert final.turn_count == 2
    assert final.repair_count == 0
    assert executed[:32] == [("get_frames", i) for i in range(32)]
    assert ("get_frames", 32) not in executed
    results = {m["tool_call_id"]: json.loads(m["content"]) for m in turns[1] if m["role"] == "tool"}
    # Every call of the first turn has a result: run ones ok, the rest deferred for re-request.
    assert set(results) == {c["id"] for c in first}
    assert {results[f"f{i}"]["status"] for i in range(32)} == {"ok"}
    assert {results[f"f{i}"]["status"] for i in range(32, 35)} == {"skipped"}


def test_resume_can_raise_exhausted_repair_limit_and_keeps_counts(
    run_context, source_with_active_set, project
):
    from frameflow.api.schemas.ai_runs import AIRunResume

    ctx, create = run_context
    view = create(source_with_active_set[0])
    ctx.db.connection().execute(
        "UPDATE ai_runs SET state='waiting_review', step='review_required', repair_count=3, "
        "turn_count=5 WHERE id=?",
        (view.id,),
    )
    with pytest.raises(InvalidStateTransition, match="decrease"):
        runs.resume_run(ctx, project.id, view.id, AIRunResume(max_repairs=2))
    resumed = runs.resume_run(ctx, project.id, view.id, AIRunResume(max_repairs=6))
    assert resumed.state == "queued"
    assert (resumed.repair_count, resumed.max_repairs, resumed.turn_count) == (3, 6, 5)


def test_create_accepts_fifty_repairs(run_context, source_with_active_set):
    _, create = run_context
    source, _ = source_with_active_set
    assert create(source, max_repairs=50).max_repairs == 50
    with pytest.raises(ValueError):
        AIRunCreate(connection_id="c", expected_editor_revision=0, max_repairs=51)


def test_start_mode_run_is_idempotent_and_requires_connection(
    app_db, run_context, source_with_active_set, project
):
    from frameflow.domain.workflow import WorkflowSettings
    from frameflow.errors import AIConfigMissing

    ctx, _ = run_context
    source, _ = source_with_active_set
    settings = WorkflowSettings(ai_connection_id="connection", max_turns=33, max_repairs=7)
    with app_db.transaction() as tx:
        with pytest.raises(AIConfigMissing):
            runs.start_workflow_run(
                tx, source=source, settings=WorkflowSettings(), note=None
            )
        with pytest.raises(AIConfigMissing):
            runs.start_workflow_run(
                tx,
                source=source,
                settings=WorkflowSettings(ai_connection_id="gone"),
                note=None,
            )
        run_id = runs.start_workflow_run(
            tx, source=source, settings=settings, note="giữ nhạc nền"
        )
        assert run_id
        assert (
            runs.start_workflow_run(
                tx, source=source, settings=settings, note=None
            )
            is None
        )
    view = runs.get_run(ctx, project.id, run_id)
    assert (view.max_turns, view.max_repairs, view.state) == (33, 7, "queued")
    assert app_db.connection().execute("SELECT mode FROM ai_runs").fetchone()[0] == "ai_auto"
    row = app_db.connection().execute("SELECT * FROM ai_runs WHERE id=?", (run_id,)).fetchone()
    assert row["goal"] == "giữ nhạc nền"
    assert row["expected_editor_revision"] == source.editor_revision
    assert row["connection_id"] == "connection"


def test_start_mode_run_with_active_run_returns_none_even_without_connection(
    app_db, run_context, source_with_active_set
):
    from frameflow.domain.workflow import WorkflowSettings

    source, _ = source_with_active_set
    with app_db.transaction() as tx:
        assert runs.start_workflow_run(
            tx,
            source=source,
            settings=WorkflowSettings(ai_connection_id="connection"),
            note=None,
        )
        for settings in (WorkflowSettings(), WorkflowSettings(ai_connection_id="gone")):
            assert (
                runs.start_workflow_run(
                    tx, source=source, settings=settings, note=None
                )
                is None
            )


def _put_ai_settings(app_db):
    from frameflow.db.repositories.workflow import put_workflow_settings
    from frameflow.domain.workflow import WorkflowSettings

    with app_db.transaction() as tx:
        put_workflow_settings(tx, WorkflowSettings(ai_connection_id="connection"))


def test_continue_starts_new_run_with_issues_in_goal(
    app_db, run_context, source_with_active_set, project
):
    ctx, create = run_context
    source, _ = source_with_active_set
    _put_ai_settings(app_db)
    first = create(source, goal="goal cũ")
    app_db.connection().execute(
        "UPDATE ai_runs SET state='waiting_review', step='review_required', issues=? WHERE id=?",
        (json.dumps([{"type": "audio_review", "detail": "câu 3 bị vội"}]), first.id),
    )
    app_db.connection().execute("UPDATE ai_runs SET state='failed' WHERE id=?", (first.id,))
    started = runs.continue_run(ctx, project.id, source.id, "nghe lại câu 3")
    assert started.id != first.id
    assert started.state == "queued"
    goal = (
        app_db.connection()
        .execute("SELECT goal FROM ai_runs WHERE id=?", (started.id,))
        .fetchone()[0]
    )
    assert "nghe lại câu 3" in goal
    assert "câu 3 bị vội" in goal
    assert "failed" in goal and "review_required" in goal


def test_continue_keeps_approval_note_issues_and_recap_with_a_long_video_note(
    app_db, run_context, source_with_active_set, project
):
    """N1: only the video note is trimmed; the newest instructions always reach the model."""
    from frameflow.db.repositories.workflow import set_source_workflow_note

    ctx, create = run_context
    source, _ = source_with_active_set
    _put_ai_settings(app_db)
    first = create(source, goal="goal cũ")
    app_db.connection().execute(
        "UPDATE ai_runs SET state='failed', step='review_required', issues=? WHERE id=?",
        (json.dumps([{"type": "audio_review", "detail": "câu 3 bị vội"}]), first.id),
    )
    # A 3000-character video note whose opt-in token sits at the very end.
    video_note = ("giữ tên riêng " * 300)[: 3000 - len(" allow_user_edits")] + " allow_user_edits"
    assert len(video_note) == 3000
    with app_db.transaction() as tx:
        set_source_workflow_note(tx, source.id, note=video_note)
    started = runs.continue_run(ctx, project.id, source.id, "nghe lại câu 3")
    row = (
        app_db.connection()
        .execute("SELECT goal, checkpoint FROM ai_runs WHERE id=?", (started.id,))
        .fetchone()
    )
    goal = row[0]
    assert len(goal) <= 3000
    assert goal.startswith("nghe lại câu 3")
    assert "câu 3 bị vội" in goal
    assert "Previous run: state=failed, step=review_required" in goal
    assert "Video note: giữ tên riêng" in goal  # trimmed, not dropped
    # The token was trimmed away with the end of the video note: the model never sees it,
    # so it does not opt in.
    assert "allow_user_edits" not in goal
    assert json.loads(row[1])["allow_user_edits"] is False


def test_continue_refused_while_active(app_db, run_context, source_with_active_set, project):
    ctx, create = run_context
    source, _ = source_with_active_set
    _put_ai_settings(app_db)
    create(source)
    with pytest.raises(InvalidStateTransition):
        runs.continue_run(ctx, project.id, source.id, None)


def test_continue_without_previous_run_is_refused(
    app_db, run_context, source_with_active_set, project
):
    ctx, _ = run_context
    source, _ = source_with_active_set
    _put_ai_settings(app_db)
    with pytest.raises(InvalidStateTransition):
        runs.continue_run(ctx, project.id, source.id, None)


def test_run_summary_lists_latest_review_per_scope(
    app_db, run_context, source_with_active_set, project
):
    ctx, create = run_context
    source, _ = source_with_active_set
    run = create(source)
    for scope, status in (("source", "fail"), ("source", "pass"), ("preview", "fail")):
        app_db.connection().execute(
            "INSERT INTO ai_quality_reports VALUES(?,?,?,?,?,?,?,?)",
            (
                f"{scope}{status}",
                run.id,
                0,
                0,
                scope,
                "s",
                json.dumps({"status": status, "scope": scope, "summary": f"{scope} {status}"}),
                f"2026-01-01T00:00:0{1 if status == 'fail' and scope == 'source' else 2}Z",
            ),
        )
    summary = runs.run_summary(ctx, project.id, run.id)
    assert {(r.scope, r.outcome) for r in summary.reviews} == {
        ("source", "pass"),
        ("preview", "fail"),
    }


def test_run_summary_counts_distinct_cues_translated_and_voice(
    app_db, run_context, source_with_active_set, project, make_artifact
):
    from frameflow.db.repositories.sources import set_localization_settings
    from frameflow.services.setup import default_localization_settings

    ctx, create = run_context
    source, seg = source_with_active_set
    run = create(source)
    conn = app_db.connection()
    for n, (before, after) in enumerate(
        (([{"id": seg.id}], [{"id": seg.id}]), ([{"id": seg.id}], [{"id": "other"}]))
    ):
        conn.execute(
            "INSERT INTO ai_content_revisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run.id,
                source.id,
                f"c{n}",
                "ai",
                "segments",
                0,
                None,
                "r",
                "[]",
                json.dumps(before),
                json.dumps(after),
                "{}",
                None,
                "2026-01-01T00:00:00Z",
            ),
        )
    conn.execute("UPDATE segments SET translated_text='xin chào' WHERE id=?", (seg.id,))
    before = runs.run_summary(ctx, project.id, run.id)
    assert (before.cues_changed, before.cues_translated, before.voice_chosen) == (2, 1, None)
    ref = make_artifact(
        kind="voice_reference",
        rel_path="refs/giong-nu.wav",
        content=b"wav",
        source_video_id=source.id,
    )
    settings = default_localization_settings()
    settings = settings.model_copy(
        update={
            "voice": settings.voice.model_copy(
                update={
                    "reference_artifact_id": ref.id,
                    "reference_sha256": ref.sha256,
                    "reference_text": "xin chào",
                }
            )
        }
    )
    with app_db.transaction() as tx:
        set_localization_settings(tx, source.id, settings)
    assert runs.run_summary(ctx, project.id, run.id).voice_chosen == "giong-nu.wav"


def test_continue_starts_from_the_latest_run(app_db, run_context, source_with_active_set, project):
    ctx, create = run_context
    source, _ = source_with_active_set
    _put_ai_settings(app_db)
    older = create(source)
    app_db.connection().execute("UPDATE ai_runs SET state='failed' WHERE id=?", (older.id,))
    latest = create(source)
    app_db.connection().execute(
        "UPDATE ai_runs SET state='completed', step='completed' WHERE id=?", (latest.id,)
    )
    started = runs.continue_run(ctx, project.id, source.id, None)
    assert started.id not in (older.id, latest.id) and started.state == "queued"
    goal = app_db.connection().execute("SELECT goal FROM ai_runs WHERE id=?", (started.id,)).fetchone()[0]
    assert "completed" in goal  # the recap describes the latest run, not the older failed one


def _saved_checkpoint(ctx, run_id):
    return json.loads(
        ctx.db.connection()
        .execute("SELECT checkpoint FROM ai_runs WHERE id=?", (run_id,))
        .fetchone()[0]
    )


def _unreachable(*_a, **_k):
    raise FrameFlowError(
        ErrorCode.PROVIDER_UNREACHABLE, "Could not connect to the API endpoint", status_code=502
    )


def test_unreachable_twice_then_success_needs_no_user_action(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    calls = 0

    def generate(*_a, **_k):
        nonlocal calls
        calls += 1
        if calls <= 2:
            return _unreachable()
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    worker = _coordinator(ctx, generate)
    _drain(worker)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.step, run.turn_count) == ("queued", "request", 0)
    assert run.error_detail == "Could not connect to the API endpoint. Retrying in 5 s (1/5)"
    retry = _saved_checkpoint(ctx, view.id)["auto_retry"]
    assert (retry["code"], retry["attempt"]) == ("PROVIDER_UNREACHABLE", 1)
    assert retry["next_at"] == pytest.approx(clock.now + 5)
    with ctx.db.transaction() as tx:
        summary = latest_ai_run(tx.conn, source.id, [])
    # Shown as a run in progress, with structured data the UI renders in its own language.
    assert summary is not None and summary.state == "queued" and summary.error is None
    assert summary.detail == "Asking the AI"
    assert (summary.retry_attempt, summary.retry_limit, summary.retry_code) == (
        1, 5, "PROVIDER_UNREACHABLE"
    )
    assert summary.retry_next_at == (
        datetime.fromtimestamp(retry["next_at"], UTC).isoformat(timespec="seconds")
    ).replace("+00:00", "Z")
    assert (run.retry_attempt, run.retry_limit, run.retry_next_at) == (
        1, 5, summary.retry_next_at
    )

    # Not claimable before next_at, claimable at it.
    clock.advance(4.9)
    assert runs.claim(ctx.db) is None and not worker.process_once()
    clock.advance(0.1)
    _drain(worker)
    run = runs.get_run(ctx, project.id, view.id)
    assert run.state == "queued" and calls == 2
    assert run.error_detail == "Could not connect to the API endpoint. Retrying in 15 s (2/5)"

    clock.advance(15)
    _drain(worker)
    final = runs.get_run(ctx, project.id, view.id)
    assert (final.state, final.turn_count, final.error_detail) == ("completed", 1, None)
    assert calls == 3
    assert "auto_retry" not in _saved_checkpoint(ctx, view.id)


def test_unreachable_retries_run_out_then_pause_and_resume_gets_a_fresh_budget(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    calls = 0

    def generate(*_a, **_k):
        nonlocal calls
        calls += 1
        return _unreachable()

    worker = _coordinator(ctx, generate)
    waits = []
    for _ in range(5):
        _drain(worker)
        retry = _saved_checkpoint(ctx, view.id)["auto_retry"]
        waits.append(round(retry["next_at"] - clock.now))
        clock.advance(waits[-1])
    assert waits == list(_UNREACHABLE_DELAYS)
    _drain(worker)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.step, calls) == ("waiting_review", "connection_failed", 6)
    assert run.error_detail == "Could not connect to the API endpoint"
    assert "auto_retry" not in _saved_checkpoint(ctx, view.id)

    assert runs.resume_run(ctx, project.id, view.id).state == "queued"
    _drain(worker)
    assert calls == 7
    assert runs.get_run(ctx, project.id, view.id).error_detail.endswith("Retrying in 5 s (1/5)")


def test_rate_limit_honours_retry_after_capped_and_falls_back_to_the_schedule(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    retry_after = [90, 3600, None, None, None, None]
    calls = 0

    def generate(*_a, **_k):
        nonlocal calls
        seconds = retry_after[calls]
        calls += 1
        raise FrameFlowError(
            ErrorCode.PROVIDER_RATE_LIMITED,
            "API quota or rate limit reached",
            status_code=429,
            details={"retry_after_s": seconds} if seconds is not None else None,
        )

    worker = _coordinator(ctx, generate)
    waits = []
    for _ in range(5):
        _drain(worker)
        waits.append(round(_saved_checkpoint(ctx, view.id)["auto_retry"]["next_at"] - clock.now))
        run = runs.get_run(ctx, project.id, view.id)
        assert run.state == "queued"
        clock.advance(waits[-1] - 1)
        assert not worker.process_once()  # one second early
        clock.advance(1)
    # 90 s from the header, 3600 s capped at 10 min, then the schedule's 3rd to 5th delays.
    assert waits == [90, 600, 120, 300, 600]
    assert run.error_detail == "API quota or rate limit reached. Retrying in 600 s (5/5)"
    _drain(worker)
    final = runs.get_run(ctx, project.id, view.id)
    assert (final.state, final.step, calls) == ("waiting_quota", "request", 6)
    assert "auto_retry" not in _saved_checkpoint(ctx, view.id)


def test_rate_limit_without_header_starts_at_thirty_seconds(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])

    def generate(*_a, **_k):
        raise FrameFlowError(ErrorCode.PROVIDER_RATE_LIMITED, "Rate limited", status_code=429)

    _drain(_coordinator(ctx, generate))
    run = runs.get_run(ctx, project.id, view.id)
    assert run.state == "queued" and run.error_detail == "Rate limited. Retrying in 30 s (1/5)"


def test_gateway_errors_retry_five_times_then_keep_the_unknown_outcome(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    calls = 0

    def generate(*_a, **_k):
        nonlocal calls
        calls += 1
        raise FrameFlowError(
            ErrorCode.PROVIDER_OUTCOME_UNKNOWN,
            "Unknown",
            status_code=502,
            details={"not_processed": True},
        )

    worker = _coordinator(ctx, generate)
    waits = []
    for _ in range(5):
        _drain(worker)
        waits.append(round(_saved_checkpoint(ctx, view.id)["auto_retry"]["next_at"] - clock.now))
        assert runs.get_run(ctx, project.id, view.id).state == "queued"
        clock.advance(waits[-1])
    assert waits == [10, 30, 90, 180, 300]
    _drain(worker)
    final = runs.get_run(ctx, project.id, view.id)
    assert (final.state, final.step, calls) == ("waiting_review", "request_unknown", 6)
    assert final.turn_count == 6 - 5  # only the last, unexplained try keeps its turn
    with pytest.raises(InvalidStateTransition, match="unknown outcome"):
        runs.resume_run(ctx, project.id, view.id)


def test_user_can_cancel_while_the_run_waits_for_a_retry(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    calls = 0

    def generate(*_a, **_k):
        nonlocal calls
        calls += 1
        return _unreachable()

    worker = _coordinator(ctx, generate)
    _drain(worker)
    assert runs.get_run(ctx, project.id, view.id).state == "queued"
    assert runs.cancel_run(ctx, project.id, view.id).state == "cancelled"
    clock.advance(3600)
    assert runs.claim(ctx.db) is None and not worker.process_once()
    assert calls == 1
    assert runs.get_run(ctx, project.id, view.id).state == "cancelled"


def test_a_cancel_during_the_retried_request_is_not_overwritten(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    worker = _coordinator(ctx, _unreachable)
    _drain(worker)
    clock.advance(5)

    def cancel_then_fail(*_a, **_k):
        runs.cancel_run(ctx, project.id, view.id)
        return _unreachable()

    _drain(_coordinator(ctx, cancel_then_fail))
    assert runs.get_run(ctx, project.id, view.id).state == "cancelled"


def test_retry_waiting_run_does_not_block_other_work_and_keeps_its_place(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    _drain(_coordinator(ctx, _unreachable))
    row = ctx.db.connection().execute(
        "SELECT state, step FROM ai_runs WHERE id=?", (view.id,)
    ).fetchone()
    assert tuple(row) == ("queued", "request")
    assert runs.claim(ctx.db) is None
    clock.advance(5)
    claimed = runs.claim(ctx.db)
    assert claimed is not None and claimed["id"] == view.id and claimed["step"] == "request"


def test_failure_after_a_success_restarts_the_retry_count(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    calls = 0

    def generate(*_a, **_k):
        nonlocal calls
        calls += 1
        if calls in (1, 2, 4):
            return _unreachable()
        # Success: one tool-less text answer would end the turn, so keep going with the gate.
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    outcomes = iter([False, True])

    def gate(*_a):
        return {"status": "pass"} if next(outcomes) else {"status": "fail", "issues": [{"code": "x"}]}

    worker = _coordinator(ctx, generate, gate=gate)
    _drain(worker)
    clock.advance(5)
    _drain(worker)
    assert runs.get_run(ctx, project.id, view.id).error_detail.endswith("(2/5)")
    clock.advance(15)
    _drain(worker)  # call 3 succeeds, the gate asks for a repair, call 4 fails again
    run = runs.get_run(ctx, project.id, view.id)
    assert run.state == "queued" and calls == 4
    assert run.error_detail == "Could not connect to the API endpoint. Retrying in 5 s (1/5)"
    assert run.retry_attempt == 1


def test_connection_and_quota_pauses_give_the_turn_back_but_unknown_keeps_it(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    worker = _coordinator(ctx, _unreachable)
    for delay in (*_UNREACHABLE_DELAYS, 0):
        _drain(worker)
        clock.advance(delay)
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.step, run.turn_count) == ("connection_failed", 0)

    ctx.db.connection().execute("UPDATE ai_runs SET state='cancelled' WHERE id=?", (view.id,))
    quota = create(source)

    def payment(*_a, **_k):
        raise FrameFlowError(
            ErrorCode.PROVIDER_RATE_LIMITED, "Quota", status_code=429, details={"auto_retry": False}
        )

    _drain(_coordinator(ctx, payment))
    run = runs.get_run(ctx, project.id, quota.id)
    assert (run.state, run.turn_count) == ("waiting_quota", 0)

    ctx.db.connection().execute("UPDATE ai_runs SET state='cancelled' WHERE id=?", (quota.id,))
    unknown = create(source)

    def lost(*_a, **_k):
        raise FrameFlowError(ErrorCode.PROVIDER_OUTCOME_UNKNOWN, "Lost", status_code=502)

    for delay in (*_UNKNOWN_DELAYS, 0):
        _drain(_coordinator(ctx, lost))
        clock.advance(delay)
    run = runs.get_run(ctx, project.id, unknown.id)
    assert (run.step, run.turn_count) == ("request_unknown", 6)


def test_unverifiable_certificate_pauses_without_retrying(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    calls = 0

    def generate(*_a, **_k):
        nonlocal calls
        calls += 1
        raise FrameFlowError(
            ErrorCode.PROVIDER_UNREACHABLE,
            "The API endpoint's certificate could not be verified",
            status_code=502,
            details={"auto_retry": False},
        )

    _drain(_coordinator(ctx, generate))
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.step, calls) == ("waiting_review", "connection_failed", 1)


def test_a_retry_time_far_in_the_future_means_the_clock_moved_back(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    _drain(_coordinator(ctx, _unreachable))
    assert runs.claim(ctx.db) is None
    clock.advance(-3600)  # the system clock was set back
    claimed = runs.claim(ctx.db)
    assert claimed is not None and claimed["id"] == view.id


def test_shutdown_requeue_drops_a_stale_retry_note(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    _drain(_coordinator(ctx, _unreachable))
    clock.advance(5)
    claimed = runs.claim(ctx.db)
    assert claimed is not None  # running again, before its request was sent
    worker = _coordinator(ctx, _unreachable)
    worker._active = claimed
    worker.thread.join = lambda timeout=None: None  # the thread was never started
    worker.stop()
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.error_detail, run.retry_next_at) == ("queued", None, None)
    assert "auto_retry" not in _saved_checkpoint(ctx, view.id)


def test_continue_keeps_the_voice_step_start(app_db, run_context, source_with_active_set, project):
    ctx, create = run_context
    source, _ = source_with_active_set
    _put_ai_settings(app_db)
    voice = create(source)
    app_db.connection().execute(
        "UPDATE ai_runs SET state='failed', checkpoint=json_set(checkpoint,'$.start_from','voice') "
        "WHERE id=?",
        (voice.id,),
    )
    started = runs.continue_run(ctx, project.id, source.id, None)
    assert _saved_checkpoint(ctx, started.id)["start_from"] == "voice"
    app_db.connection().execute("UPDATE ai_runs SET state='failed' WHERE id=?", (started.id,))
    plain = create(source)
    app_db.connection().execute("UPDATE ai_runs SET state='failed' WHERE id=?", (plain.id,))
    again = runs.continue_run(ctx, project.id, source.id, None)
    assert "start_from" not in _saved_checkpoint(ctx, again.id)


def _set_enabled(app_db, enabled):
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE ai_connections SET enabled=? WHERE id='connection'", (int(enabled),))


def test_turned_off_connection_is_never_picked_for_a_new_run(
    app_db, run_context, source_with_active_set
):
    from frameflow.domain.workflow import WorkflowSettings
    from frameflow.errors import AIConfigMissing, AIConnectionDisabled

    _, create = run_context
    source, _ = source_with_active_set
    _set_enabled(app_db, False)
    settings = WorkflowSettings(ai_connection_id="connection")
    with app_db.transaction() as tx, pytest.raises(AIConnectionDisabled) as raised:
        runs.start_workflow_run(tx, source=source, settings=settings, note=None)
    # The workflow start paths catch a missing configuration: a turned-off one is one of those.
    assert isinstance(raised.value, AIConfigMissing)
    assert raised.value.code == ErrorCode.AI_CONNECTION_DISABLED
    assert raised.value.details == {"label": "Gemini"}
    # An explicit choice in the AI tab is refused too.
    with pytest.raises(AIConnectionDisabled):
        create(source)
    assert app_db.connection().execute("SELECT COUNT(*) FROM ai_runs").fetchone()[0] == 0

    _set_enabled(app_db, True)
    with app_db.transaction() as tx:
        assert runs.start_workflow_run(tx, source=source, settings=settings, note=None)


def test_a_run_already_using_a_connection_goes_on_after_it_is_turned_off(
    app_db, run_context, source_with_active_set, project
):
    from frameflow.ai.connections import set_enabled

    ctx, create = run_context
    source, _ = source_with_active_set
    view = create(source)
    revision = app_db.connection().execute(
        "SELECT revision FROM ai_connections WHERE id='connection'"
    ).fetchone()[0]
    off = set_enabled(ctx, "connection", False)
    # No new revision: the run's connection pin still matches, so its requests continue.
    assert off.enabled is False and off.revision == revision
    run = app_db.connection().execute("SELECT * FROM ai_runs WHERE id=?", (view.id,)).fetchone()
    with app_db.transaction() as tx:
        runs.check_pins(tx, dict(run))


def test_resume_carries_the_owner_answer_to_the_model(run_context, source_with_active_set, project):
    import json

    from frameflow.api.schemas.ai_runs import AIRunResume

    ctx, create = run_context
    source = source_with_active_set[0]
    view = create(source)
    conn = ctx.db.connection()
    conn.execute("UPDATE ai_runs SET state='waiting_review', step='review_required' WHERE id=?", (view.id,))
    answer = "Đồng ý, được sửa thời gian mọi câu đọc. Không cần hỏi lại."
    runs.resume_run(ctx, project.id, view.id, AIRunResume(note=answer))
    checkpoint = json.loads(conn.execute("SELECT checkpoint FROM ai_runs WHERE id=?", (view.id,)).fetchone()[0])
    last = checkpoint["messages"][-1]
    assert last["role"] == "user" and answer in last["content"] and "Owner's answer" in last["content"]
    # Without a note nothing extra is added.
    conn.execute("UPDATE ai_runs SET state='waiting_review', step='review_required' WHERE id=?", (view.id,))
    runs.resume_run(ctx, project.id, view.id, AIRunResume())
    again = json.loads(conn.execute("SELECT checkpoint FROM ai_runs WHERE id=?", (view.id,)).fetchone()[0])
    assert "Owner's answer" not in again["messages"][-1]["content"]
