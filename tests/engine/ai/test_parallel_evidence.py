"""Requested media is reviewed in small chunks sent to the provider at the same time."""

import json
import threading
import time
from typing import Any

import pytest
from frameflow.ai import evidence_batches, runs
from frameflow.ai.contracts import AITurn
from frameflow.ai.coordinator import AICoordinator
from frameflow.api.context import AppContext
from frameflow.api.schemas.ai_runs import AIRunCreate
from frameflow.config import SidecarSettings
from frameflow.errors import ErrorCode, FrameFlowError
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
            ("connection", "Gemini", "gemini", "gemini_native",
             "https://example.com/v1beta", "gemini-test", 20, 1, tx.now_iso),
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
    def __init__(self) -> None:
        self.now = time.time()

    def time(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = _Clock()
    monkeypatch.setattr("frameflow.ai.runs.time", fake)
    monkeypatch.setattr("frameflow.ai.coordinator.time", fake)
    return fake


def _drain(coordinator: AICoordinator) -> None:
    for _ in range(100):
        if not coordinator.process_once():
            return
    pytest.fail("run did not reach a pause or terminal state")


def _blocks(letters: str, size: int) -> list[dict[str, str]]:
    return [{"type": "audio", "mime_type": "audio/wav", "data_base64": c * size} for c in letters]


def _coordinator(ctx, generate, letters: str, size: int) -> AICoordinator:
    return AICoordinator(
        ctx,
        generate=generate,
        definitions=lambda: [{"name": "get_quality_report"}],
        initial_context=lambda *_: [{"role": "user", "content": [
            {"type": "text", "text": "Evidence for requested samples."}, *_blocks(letters, size),
        ]}],
        check_completion=lambda *_: {"status": "pass"},
    )


def _media(messages: list[dict[str, Any]]) -> str:
    return "".join(
        b["data_base64"][0] for m in messages if isinstance(m.get("content"), list)
        for b in m["content"] if b.get("type") == "audio"
    )


def _checkpoint(ctx, run_id: str) -> dict[str, Any]:
    return json.loads(ctx.db.connection().execute(
        "SELECT checkpoint FROM ai_runs WHERE id=?", (run_id,)
    ).fetchone()[0])


def test_plan_splits_all_pending_media_in_order_and_keeps_block_positions() -> None:
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "a"}, *_blocks("AB", 250_000)]},
        {"role": "user", "content": "plain"},
        {"role": "user", "content": [*_blocks("C", 250_000), {"type": "text", "text": "t"},
                                     *_blocks("DE", 250_000)]},
    ]
    chunks = evidence_batches.plan_parallel_batches(messages)
    assert chunks == [{(0, 1), (0, 2)}, {(2, 0), (2, 2)}, {(2, 3)}]
    request = evidence_batches.parallel_batch_request(messages, chunks[1], 2, 3)
    assert _media(request) == "CD"
    assert "original content blocks 1, 3" in json.dumps(request)
    assert "(2 of 3)" in request[-1]["content"]


def test_a_block_over_the_chunk_size_gets_its_own_chunk() -> None:
    messages = [{"role": "user", "content": _blocks("ABC", 800_000)}]
    assert evidence_batches.plan_parallel_batches(messages) == [{(0, 0)}, {(0, 1)}, {(0, 2)}]


def test_run_bounded_honours_the_worker_limit_and_the_stop_signal() -> None:
    lock = threading.Lock()
    active = peak = 0

    def task() -> int:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return 1

    outcomes = evidence_batches.run_bounded([task] * 8, max_workers=3)
    assert peak == 3 and all(o.done and o.value == 1 for o in outcomes)
    stopped = evidence_batches.run_bounded([task] * 3, max_workers=3, should_stop=lambda: True)
    assert not any(o.done for o in stopped)


def test_chunks_overlap_and_observations_are_saved_in_chunk_order(
    run_context, source_with_active_set, project, caplog
):
    caplog.set_level("INFO", logger="frameflow.ai.coordinator")
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=20)
    lock = threading.Lock()
    barrier = threading.Barrier(4, timeout=10)
    state = {"started": 0, "active": 0, "peak": 0}
    requests: list[list[dict[str, Any]]] = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        media = _media(messages)
        if not media:  # the final turn, with tools
            assert definitions
            requests.append(json.loads(json.dumps(messages)))
            return AITurn({"role": "assistant", "content": "Finished"}, [], {"input_tokens": 1})
        assert definitions == []
        with lock:
            state["started"] += 1
            first_wave = state["started"] <= 4
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
            requests.append(json.loads(json.dumps(messages)))
        if first_wave:
            barrier.wait()  # only passes when all four requests are in flight together
        with lock:
            state["active"] -= 1
        return AITurn({"role": "assistant", "content": f"saw {media}"}, [], {"input_tokens": 1})

    # 8 samples of 250 KB: four chunks of two samples, all in flight together.
    coordinator = _coordinator(ctx, generate, "ABCDEFGH", 250_000)
    _drain(coordinator)
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed"
    assert state["peak"] == 4
    # The round of four chunks is one turn, the final request another; usage counts all five.
    assert final.turn_count == 2 and final.usage == {"input_tokens": 5}
    observations = [
        m["content"] for m in _checkpoint(ctx, view.id)["messages"] if m.get("evidence_batch_summary")
    ]
    # The checkpoint of a completed run is the history: observations follow chunk order.
    assert observations == [
        "[Evidence chunk 1 of 4] saw AB", "[Evidence chunk 2 of 4] saw CD",
        "[Evidence chunk 3 of 4] saw EF", "[Evidence chunk 4 of 4] saw GH",
    ]
    assert "data_base64" not in json.dumps(_checkpoint(ctx, view.id)["messages"])
    # Every chunk request carried only its own media, labelled with the original block numbers.
    chunk_requests = sorted((r for r in requests if _media(r)), key=_media)
    assert [_media(r) for r in chunk_requests] == ["AB", "CD", "EF", "GH"]
    assert "original content blocks 2, 3" in json.dumps(chunk_requests[0])
    assert "original content blocks 8, 9" in json.dumps(chunk_requests[3])
    assert "other requested media is reviewed in separate requests" in json.dumps(chunk_requests[0])
    final_request = requests[-1]
    assert _media(final_request) == ""
    assert [m["content"] for m in final_request if m.get("evidence_batch_summary")] == observations
    assert "reviewed in evidence chunks" in final_request[-1]["content"]
    assert caplog.text.count("AI model request") == 5
    assert "AI evidence parallel" in caplog.text and "chunks=4" in caplog.text
    assert "wall_ms=" in caplog.text


def test_a_failed_chunk_stays_pending_while_the_others_are_saved(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=20)
    failed_once = threading.Event()
    received: list[tuple[str, bool]] = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        media = _media(messages)
        received.append((media, bool(definitions)))
        if media == "C" and not failed_once.is_set():
            failed_once.set()
            raise FrameFlowError(ErrorCode.PROVIDER_OUTCOME_UNKNOWN, "Unknown", status_code=502)
        return AITurn({"role": "assistant", "content": f"saw {media or 'all'}"}, [],
                      {"input_tokens": 1})

    coordinator = _coordinator(ctx, generate, "ABCD", 500_000)  # four chunks of one sample
    assert coordinator.process_once()  # initialize
    assert coordinator.process_once()  # chunk C fails, the other three are saved
    waiting = runs.get_run(ctx, project.id, view.id)
    assert (waiting.state, waiting.step) == ("queued", "request")
    assert waiting.retry_code == "MODEL_OUTCOME_UNKNOWN"
    assert waiting.turn_count == 1  # the whole round, failed (maybe billed) chunk included
    assert waiting.usage == {"input_tokens": 3}
    saved = _checkpoint(ctx, view.id)
    pending = [b["data_base64"][0] for b in saved["messages"][0]["content"]
               if b.get("type") == "audio"]
    assert pending == ["C"]
    assert [m["content"] for m in saved["messages"] if m.get("evidence_batch_summary")] == [
        "[Evidence chunk 1 of 4] saw A", "[Evidence chunk 2 of 4] saw B",
        "[Evidence chunk 4 of 4] saw D",
    ]
    clock.advance(5)
    _drain(coordinator)
    # The failed sample alone is the final batch: sent once more, now with tools.
    assert received[-1] == ("C", True)
    assert sum(1 for media, _ in received if media == "C") == 2
    assert runs.get_run(ctx, project.id, view.id).state == "completed"


def test_several_failed_chunks_are_retried_in_parallel_again(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=20)
    attempts: dict[str, int] = {}
    lock = threading.Lock()

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        media = _media(messages)
        with lock:
            attempts[media] = attempts.get(media, 0) + 1
            first = attempts[media] == 1
        if media in {"B", "C"} and first:
            raise FrameFlowError(ErrorCode.PROVIDER_UNREACHABLE, "Down", status_code=503)
        return AITurn({"role": "assistant", "content": f"saw {media or 'all'}"}, [], {})

    coordinator = _coordinator(ctx, generate, "ABCD", 500_000)
    _drain(coordinator)
    waiting = runs.get_run(ctx, project.id, view.id)
    assert waiting.state == "queued" and waiting.retry_code == "PROVIDER_UNREACHABLE"
    # An unreachable provider processed nothing: the two answered chunks count as one turn.
    assert waiting.turn_count == 1
    clock.advance(5)
    _drain(coordinator)
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    assert attempts["B"] == attempts["C"] == 2 and attempts["A"] == attempts["D"] == 1


def test_a_round_of_chunks_counts_as_one_turn_whatever_the_chunk_count(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=3)
    received: list[str] = []
    lock = threading.Lock()

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        media = _media(messages)
        with lock:
            received.append(media)
        return AITurn({"role": "assistant", "content": f"saw {media}"}, [], {"input_tokens": 1})

    coordinator = _coordinator(ctx, generate, "ABCDEFGH", 500_000)  # eight chunks, max_turns 3
    _drain(coordinator)
    final = runs.get_run(ctx, project.id, view.id)
    assert sorted(m for m in received if m) == list("ABCDEFGH")  # every chunk is sent
    assert (final.state, final.turn_count) == ("completed", 2)  # the round, then the final turn
    assert final.usage == {"input_tokens": 9}  # but every response is accounted for


def test_chunk_requests_carry_only_the_context_that_produced_their_media() -> None:
    def evidence(call_id: str, letters: str) -> list[dict[str, Any]]:
        return [
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": call_id, "name": "get_audio_excerpt", "arguments": {"start": 1}},
            ]},
            {"role": "tool", "tool_call_id": call_id, "name": "get_audio_excerpt",
             "content": json.dumps({"status": "ok", "expected_text": f"words {call_id}"})},
            {"role": "user", "content": [
                {"type": "text", "text": f"Evidence for tool get_audio_excerpt ({call_id})."},
                *_blocks(letters, 250_000),
            ]},
        ]

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "SYSTEM PROMPT"},
        {"role": "user", "content": json.dumps(
            {"goal": "Translate it", "source": {"segments": "S" * 50_000}, "limits": {"max_turns": 9}}
        )},
        *evidence("old", "AB"),
        {"role": "assistant", "content": "an unrelated older reply"},
        {"role": "tool", "tool_call_id": "x", "name": "get_source_context", "content": "OLD" * 99},
        *evidence("new", "CDE"),
    ]
    chunks = evidence_batches.plan_parallel_batches(messages)
    assert chunks == [{(4, 1), (4, 2)}, {(9, 1), (9, 2)}, {(9, 3)}]
    request = evidence_batches.parallel_batch_request(messages, chunks[-1], len(chunks), len(chunks))
    text = json.dumps(request)
    assert request[0] == {"role": "system", "content": "SYSTEM PROMPT"}
    lead = json.loads(request[1]["content"])
    assert lead == {"goal": "Translate it", "limits": {"max_turns": 9}}  # source context left out
    assert _media(request) == "E"
    # The assistant call and result that produced this media are there, with the media's label.
    assert [m["role"] for m in request] == ["system", "user", "assistant", "tool", "user", "user"]
    assert request[2]["tool_calls"][0]["id"] == "new" and "words new" in request[3]["content"]
    assert "original content blocks 4" in request[4]["content"][0]["text"]
    # Nothing from older turns, and no other chunk's media.
    assert "words old" not in text and "unrelated older reply" not in text and "OLD" not in text
    assert "Evidence for tool get_audio_excerpt (old)" not in text
    first = evidence_batches.parallel_batch_request(messages, chunks[0], 1, len(chunks))
    assert _media(first) == "AB" and "words old" in json.dumps(first)
    assert "words new" not in json.dumps(first)


def test_every_tool_result_of_the_producing_turn_stays_paired_and_is_capped() -> None:
    calls = [{"id": "c1", "name": "a", "arguments": {}}, {"id": "c2", "name": "b", "arguments": {}}]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": "goal"},
        {"role": "assistant", "content": "", "tool_calls": calls},
        {"role": "tool", "tool_call_id": "c1", "name": "a", "content": "R" * 20_000},
        {"role": "tool", "tool_call_id": "c2", "name": "b", "content": "second"},
        {"role": "user", "content": [
            {"type": "text", "text": "Evidence for tool a (c1)."}, *_blocks("A", 10)]},
    ]
    request = evidence_batches.parallel_batch_request(messages, {(4, 1)}, 1, 1)
    assert [m["role"] for m in request] == ["user", "assistant", "tool", "tool", "user", "user"]
    assert request[3]["content"] == "second"
    assert len(request[2]["content"]) < 9_000 and "truncated" in request[2]["content"]


def test_media_that_fits_one_request_is_sent_once_with_tools(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    calls: list[tuple[str, bool]] = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        calls.append((_media(messages), bool(definitions)))
        return AITurn({"role": "assistant", "content": "Done"}, [], {"input_tokens": 1})

    coordinator = _coordinator(ctx, generate, "ABC", 450_000)  # 1.35 MB: one batch
    _drain(coordinator)
    final = runs.get_run(ctx, project.id, view.id)
    assert calls == [("ABC", True)]
    assert (final.state, final.turn_count) == ("completed", 1)
    assert "evidence_batch_count" not in _checkpoint(ctx, view.id)


def test_invalid_chunks_are_retried_without_losing_saved_ones(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=20)
    lock = threading.Lock()
    attempts: dict[str, int] = {}

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        media = _media(messages)
        with lock:
            attempts[media] = attempts.get(media, 0) + 1
            first = attempts[media] == 1
        bad = media in {"A", "C"} and first
        return AITurn(
            {"role": "assistant", "content": "" if bad else f"saw {media or 'all'}"},
            [], {"input_tokens": 1},
        )

    coordinator = _coordinator(ctx, generate, "ABCD", 500_000)
    assert coordinator.process_once() and coordinator.process_once()
    waiting = runs.get_run(ctx, project.id, view.id)
    assert waiting.retry_code == "MODEL_INVALID_RESPONSE"
    assert (waiting.turn_count, waiting.usage) == (1, {"input_tokens": 4})
    saved = _checkpoint(ctx, view.id)
    assert saved["response_recovery_prompt"]
    assert [m["content"] for m in saved["messages"] if m.get("evidence_batch_summary")] == [
        "[Evidence chunk 2 of 4] saw B", "[Evidence chunk 4 of 4] saw D",
    ]
    clock.advance(5)
    _drain(coordinator)
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    assert attempts["A"] == attempts["C"] == 2
    assert "response_recovery_prompt" not in _checkpoint(ctx, view.id)


def test_a_lost_lease_stops_sending_further_evidence_chunks(
    run_context, source_with_active_set, project, clock, monkeypatch
):
    ctx, create = run_context
    create(source_with_active_set[0], max_turns=20)
    received: list[str] = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        received.append(_media(messages))
        return AITurn({"role": "assistant", "content": "saw"}, [], {"input_tokens": 1})

    coordinator = _coordinator(ctx, generate, "ABCD", 500_000)
    real = evidence_batches.run_bounded
    seen: dict[str, Any] = {}

    def lease_lost_first(tasks, **kwargs):
        seen["should_stop"] = kwargs["should_stop"]
        assert kwargs["should_stop"]() is False
        coordinator._lost.set()  # what the lease heartbeat does when the run is cancelled
        assert kwargs["should_stop"]() is True
        return real(tasks, **kwargs)

    monkeypatch.setattr("frameflow.ai.coordinator.run_bounded", lease_lost_first)
    assert coordinator.process_once()  # initialize
    assert coordinator.process_once()  # request: the wave is cut off before any chunk is sent
    assert received == []


def test_the_heartbeat_flags_a_cancelled_run(run_context, source_with_active_set, monkeypatch):
    from frameflow.errors import AttemptFenceRejected

    ctx, create = run_context
    create(source_with_active_set[0])
    coordinator = _coordinator(ctx, None, "A", 10)
    run = runs.claim(ctx.db)
    assert run is not None
    monkeypatch.setattr(runs, "LEASE_SECONDS", 0.03)

    def rejected(*_args, **_kwargs):
        raise AttemptFenceRejected("cancelled")

    monkeypatch.setattr(runs, "leased_run", rejected)
    lost = threading.Event()
    coordinator._heartbeat(run, threading.Event(), lost)
    assert lost.is_set()


# --- Media a provider rejects, and media the connection cannot take -------------------------


def _rejected_400() -> FrameFlowError:
    return FrameFlowError(
        ErrorCode.PROVIDER_REQUEST_FAILED, "API request rejected (HTTP 400)", status_code=502,
        details={"http_status": 400},
    )


def test_send_splitting_isolates_one_bad_item_and_keeps_the_rest() -> None:
    sent: list[list[int]] = []

    def send(group: list[int]) -> str:
        sent.append(group)
        if 5 in group:
            raise _rejected_400()
        return f"saw {group}"

    budget = evidence_batches.SplitBudget()
    outcome = evidence_batches.send_splitting(list(range(8)), send, budget)
    assert outcome.rejected == [5] and outcome.failed == []
    assert sorted(i for group, _ in outcome.answered for i in group) == [0, 1, 2, 3, 4, 6, 7]
    # One bad item among eight: halves, quarters, then single items (2*log2(8) extra requests).
    assert budget.used == len(sent) - 1 == 6


def test_send_splitting_is_bounded_and_only_splits_media_rejections() -> None:
    calls = 0

    def always_rejected(group: list[int]) -> str:
        nonlocal calls
        calls += 1
        raise _rejected_400()

    budget = evidence_batches.SplitBudget()
    outcome = evidence_batches.send_splitting(list(range(40)), always_rejected, budget)
    assert budget.used == evidence_batches.MAX_SPLIT_REQUESTS == calls - 1
    assert outcome.answered == [] and outcome.failed  # the rest stays pending, with the error
    covered = outcome.rejected + [i for group, _ in outcome.failed for i in group]
    assert sorted(covered) == list(range(40))

    for error in (
        FrameFlowError(ErrorCode.PROVIDER_RATE_LIMITED, "429", status_code=429),
        FrameFlowError(ErrorCode.PROVIDER_REQUEST_FAILED, "big", status_code=502,
                       details={"http_status": 400, "rejection": "too_large"}),
    ):
        def failing(group: list[int], error: FrameFlowError = error) -> str:
            raise error

        budget = evidence_batches.SplitBudget()
        outcome = evidence_batches.send_splitting([1, 2, 3], failing, budget)
        assert budget.used == 0 and outcome.failed == [([1, 2, 3], error)]


def test_a_rejected_item_in_a_parallel_chunk_is_isolated_and_the_run_continues(
    run_context, source_with_active_set, project, caplog
):
    caplog.set_level("WARNING", logger="frameflow.ai.coordinator")
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=20)
    received: list[str] = []
    lock = threading.Lock()
    final: list[list[dict[str, Any]]] = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        media = _media(messages)
        with lock:
            received.append(media)
        if "F" in media:
            raise _rejected_400()
        if definitions:
            final.append(json.loads(json.dumps(messages)))
        return AITurn({"role": "assistant", "content": f"saw {media or 'all'}"}, [], {})

    # 8 samples of 250 KB: four chunks of two; sample F is refused by the provider.
    _drain(_coordinator(ctx, generate, "ABCDEFGH", 250_000))
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    # Chunk EF failed, then E alone was answered and F alone refused: two extra requests.
    assert sorted(m for m in received if m) == ["AB", "CD", "E", "EF", "F", "GH"]
    messages = _checkpoint(ctx, view.id)["messages"]
    assert "data_base64" not in json.dumps(messages)
    placeholders = [b["text"] for b in messages[0]["content"] if "rejected" in b.get("text", "")]
    assert placeholders == ["[media rejected by the AI provider: media block 7; not reviewed]"]
    observations = [m["content"] for m in messages if m.get("evidence_batch_summary")]
    assert "[Evidence chunk 3 of 4, part 1] saw E" in observations
    assert "media rejected by the AI provider" in json.dumps(final[-1])
    assert "media rejected by the provider" in caplog.text and "count=1" in caplog.text


def test_a_rejected_single_request_with_media_is_retried_without_the_bad_item(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=20)
    received: list[tuple[str, bool]] = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        media = _media(messages)
        received.append((media, bool(definitions)))
        if "C" in media:
            raise _rejected_400()
        return AITurn({"role": "assistant", "content": f"saw {media or 'all'}"}, [], {})

    # Four small samples fit one ordinary request (with tools); C is refused.
    _drain(_coordinator(ctx, generate, "ABCD", 1_000))
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "completed"
    assert received[0] == ("ABCD", True)  # the normal tool turn, refused
    observed = [media for media, tools in received[1:] if not tools]
    assert observed == ["ABCD", "AB", "CD", "C", "D"]  # observation requests split down to C
    assert received[-1] == ("", True)  # the tool turn again, without the refused sample
    content = _checkpoint(ctx, view.id)["messages"][0]["content"]
    assert [b["text"] for b in content if "rejected" in b.get("text", "")] == [
        "[media rejected by the AI provider: media block 4; not reviewed]"
    ]


def test_a_rejected_request_without_media_fails_as_before(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=20)
    calls: list[str] = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        calls.append(_media(messages))
        raise _rejected_400()

    _drain(_coordinator(ctx, generate, "", 1))
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "failed" and final.error_detail == "API request rejected (HTTP 400)"
    assert calls == [""]  # a small request is not retried and nothing is split


def test_audio_is_never_sent_to_a_connection_that_cannot_hear(
    run_context, source_with_active_set, project, caplog
):
    caplog.set_level("WARNING", logger="frameflow.ai.coordinator")
    ctx, create = run_context
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_connections SET capabilities_json=? WHERE id='connection'",
            (json.dumps({"text": True, "tools": True, "image": True, "audio": False}),),
        )
    view = create(source_with_active_set[0], max_turns=20)
    sent: list[str] = []

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        assert '"type": "audio"' not in json.dumps(messages)
        sent.append(json.dumps(messages))
        return AITurn({"role": "assistant", "content": "done"}, [], {})

    _drain(_coordinator(ctx, generate, "ABCDEFGH", 250_000))  # would be four audio chunks
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    assert len(sent) == 1 and "cannot hear audio" in sent[0]
    assert "kinds=audio blocks=8" in caplog.text


def test_a_rejected_block_is_labelled_with_its_tool_and_evidence_id() -> None:
    messages = [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "name": "get_audio_excerpt", "arguments": {}},
            {"id": "c2", "name": "inspect_preview", "arguments": {}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "name": "get_audio_excerpt",
         "content": json.dumps({"status": "ok", "evidence_id": "ev-audio"})},
        {"role": "tool", "tool_call_id": "c2", "name": "inspect_preview",
         "content": json.dumps({"status": "ok", "frames": [{"evidence_id": "ev-f1"}],
                                "audio_evidence_id": "ev-mix"})},
        {"role": "user", "content": [
            {"type": "text", "text": "Evidence for tool get_audio_excerpt (c1)."},
            *_blocks("A", 10)]},
        {"role": "user", "content": [
            {"type": "text", "text": "Evidence for tool inspect_preview (c2)."},
            {"type": "image", "mime_type": "image/jpeg", "data_base64": "B" * 10},
            *_blocks("C", 10)]},
    ]
    refs = evidence_batches.reject_media(messages, {(3, 1), (4, 2)})
    assert refs == [
        ("get_audio_excerpt evidence ev-audio", "ev-audio"),
        ("inspect_preview evidence ev-mix", "ev-mix"),
    ]
    assert messages[3]["content"][1]["text"] == (
        "[media rejected by the AI provider: get_audio_excerpt evidence ev-audio; not reviewed]"
    )
    assert messages[4]["content"][1]["type"] == "image"  # only the rejected block is replaced


def test_when_nothing_gets_through_no_media_is_blamed(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0], max_turns=20)
    calls: list[str] = []
    lock = threading.Lock()

    def generate(_ctx, _conn, messages, definitions, **_kwargs):
        with lock:
            calls.append(_media(messages))
        raise _rejected_400()  # e.g. a wrong model: every request is refused

    _drain(_coordinator(ctx, generate, "ABCD", 500_000))  # four one-sample chunks
    final = runs.get_run(ctx, project.id, view.id)
    assert final.state == "failed" and final.error_detail == "API request rejected (HTTP 400)"
    saved = json.dumps(_checkpoint(ctx, view.id)["messages"])
    assert "media rejected by the AI provider" not in saved  # all media is still pending
    assert len(calls) == 4  # single-sample chunks cannot be split further
