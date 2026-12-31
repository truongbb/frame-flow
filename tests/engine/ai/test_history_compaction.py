"""Long AI histories are sent compacted, and a large request the provider rejects is retried
once with a smaller history (the saved checkpoint keeps everything)."""

import copy
import json

import httpx
import pytest
from frameflow.ai import history, runs
from frameflow.ai.contracts import AITurn
from frameflow.ai.runtime import generate_turn
from frameflow.errors import ErrorCode, FrameFlowError

from tests.engine.ai.test_runs import _coordinator, _drain
from tests.engine.ai.test_runtime import MESSAGES, TOOLS, _connect

pytest_plugins = ("tests.engine.ai.test_runs",)


def _call(call_id, name, arguments=None):
    return {"id": call_id, "name": name, "arguments": arguments or {}}


def _turn(*calls, signature=None):
    message = {"role": "assistant", "content": "", "tool_calls": list(calls)}
    if signature is not None:
        message["provider_tool_calls"] = [
            {
                "id": call["id"],
                "type": "function",
                "function": {"name": call["name"], "arguments": json.dumps(call["arguments"])},
                "extra_content": {"google": {"thought_signature": signature}},
            }
            for call in calls
        ]
    return message


def _result(call_id, name, payload):
    return {
        "role": "tool", "tool_call_id": call_id, "name": name,
        "content": json.dumps(payload, ensure_ascii=False),
    }


def _long_history(work_turns=8):
    """Two full source contexts, a stale quality report and many large tool turns."""
    messages = [
        {"role": "system", "content": "Workflow instructions"},
        {"role": "user", "content": json.dumps(
            {"goal": "Localize", "source": {"segments": "0" * 5000, "candidates": []},
             "limits": {"max_turns": 99}}
        )},
        _turn(_call("s1", "get_source_context")),
        _result("s1", "get_source_context", {"status": "ok", "segments": "A" * 200_000}),
        _turn(_call("q1", "get_quality_report")),
        _result("q1", "get_quality_report", {"status": "ok", "report": "Q" * 30_000}),
        _turn(_call("y1", "synthesize_utterances", {"utterance_ids": ["u1"]})),
        _result("y1", "synthesize_utterances", {
            "status": "ok", "job_id": "job-1", "artifact_id": "art-1",
            "candidates": [{"id": "old", "note": "C" * 20_000}],
        }),
        _turn(_call("s2", "get_source_context"), _call("q2", "get_quality_report")),
        _result("s2", "get_source_context", {
            "status": "ok", "segments": "B" * 200_000, "candidates": [{"id": "new"}],
        }),
        _result("q2", "get_quality_report", {"status": "ok", "report": "R" * 30_000}),
    ]
    for number in range(work_turns):
        call_id = f"w{number}"
        messages.append(_turn(
            _call(call_id, "apply_segment_changes", {"changes": "x" * 5_000}),
            signature="S" * 3_000,
        ))
        messages.append(_result(call_id, "apply_segment_changes", {
            "status": "ok", "applied_revision": number, "log": "y" * 40_000,
        }))
    messages.append({"role": "user", "content": "These checks still need attention."})
    return messages


def _assert_paired(original, compacted):
    """Nothing is dropped or reordered, and every call still has exactly its result."""
    assert len(compacted) == len(original)
    for before, after in zip(original, compacted, strict=True):
        assert after["role"] == before["role"]
        assert after.get("tool_call_id") == before.get("tool_call_id")
        assert after.get("name") == before.get("name")
        assert [c["id"] for c in after.get("tool_calls") or []] == [
            c["id"] for c in before.get("tool_calls") or []
        ]
    calls = [c["id"] for m in compacted for c in m.get("tool_calls") or []]
    results = [m["tool_call_id"] for m in compacted if m["role"] == "tool"]
    assert sorted(calls) == sorted(results)


def _content(messages, call_id):
    return next(m["content"] for m in messages if m.get("tool_call_id") == call_id)


def test_small_history_is_sent_unchanged():
    messages = [{"role": "system", "content": "x"}, {"role": "user", "content": "go"}]
    assert history.level_for(history.text_bytes(messages)) == history.NONE
    assert history.compact(messages, history.NONE) == messages


def test_stale_snapshots_are_superseded_and_the_latest_kept():
    messages = _long_history()
    saved = copy.deepcopy(messages)
    assert history.level_for(history.text_bytes(messages)) == history.SUPERSEDED
    out = history.compact(messages, history.SUPERSEDED)
    assert messages == saved  # the durable history is never changed
    _assert_paired(messages, out)
    assert "superseded by a later get_source_context" in _content(out, "s1")
    assert "superseded by a later get_quality_report" in _content(out, "q1")
    assert _content(out, "s2") == _content(messages, "s2")
    assert _content(out, "q2") == _content(messages, "q2")
    # Only the stale field of a write result goes: its IDs stay.
    synthesized = json.loads(_content(out, "y1"))
    assert synthesized["job_id"] == "job-1" and synthesized["artifact_id"] == "art-1"
    assert "superseded" in synthesized["candidates"]
    # The goal stays; the source context it started with is stale.
    goal = json.loads(out[1]["content"])
    assert goal["goal"] == "Localize" and goal["limits"] == {"max_turns": 99}
    assert "superseded" in goal["source"]
    assert out[0] == messages[0] and out[-1] == messages[-1]
    assert history.text_bytes(out) < history.text_bytes(messages) - 250_000


def test_a_source_refresh_note_supersedes_older_tool_results():
    messages = _long_history(work_turns=0)
    messages.append({
        "role": "user",
        "content": "Refreshed.\n\n" + history.SOURCE_CONTEXT_MARK + json.dumps({"segments": "N"}),
    })
    out = history.compact(messages, history.SUPERSEDED)
    assert "superseded" in _content(out, "s2")
    assert out[-1] == messages[-1]


def test_a_huge_single_result_is_capped():
    messages = [
        {"role": "user", "content": "go"},
        _turn(_call("a", "apply_segment_changes")),
        _result("a", "apply_segment_changes", {"status": "ok", "log": "z" * 300_000}),
        _turn(_call("s", "get_source_context")),
        _result("s", "get_source_context", {"status": "ok", "segments": "s" * 300_000}),
    ]
    out = history.compact(messages, history.SUPERSEDED)
    capped = _content(out, "a")
    assert len(capped) < history.MAX_RESULT_CHARS + 500 and "truncated" in capped
    # The newest snapshot has a higher cap: it is what the model works from.
    assert _content(out, "s") == _content(messages, "s")
    _assert_paired(messages, out)


def test_aggressive_level_shrinks_old_turns_and_keeps_recent_ones():
    messages = _long_history()
    saved = copy.deepcopy(messages)
    out = history.compact(messages, history.AGGRESSIVE)
    assert messages == saved
    _assert_paired(messages, out)
    work = [m for m in out if m.get("name") == "apply_segment_changes"]
    assert all("truncated" in m["content"] for m in work[:4])
    assert all("truncated" not in m["content"] for m in work[-history.KEEP_RECENT_TURNS:])
    turns = [m for m in out if m["role"] == "assistant" and m["tool_calls"][0]["id"][0] == "w"]
    old, recent = turns[0], turns[-1]
    assert "_compacted" in old["tool_calls"][0]["arguments"]
    assert "_compacted" in old["provider_tool_calls"][0]["function"]["arguments"]
    assert "extra_content" not in old["provider_tool_calls"][0]
    assert recent["tool_calls"] == messages[-3]["tool_calls"]
    # The newest snapshots and the system prompt survive every level.
    assert _content(out, "s2") == _content(messages, "s2")
    assert out[0] == messages[0]
    assert history.text_bytes(out) < history.text_bytes(history.compact(messages, 1)) * 0.9


def test_aggressive_level_keeps_signatures_of_the_current_turn():
    messages = _long_history()
    messages.pop()  # no user text after the work turns: they are all the current turn
    out = history.compact(messages, history.AGGRESSIVE)
    for before, after in zip(messages, out, strict=True):
        if before.get("provider_tool_calls"):
            assert after == before


@pytest.mark.parametrize(
    ("details", "size", "retry"),
    [
        ({"http_status": 400, "rejection": "too_large"}, 10, True),
        ({"http_status": 413}, history.RETRY_ABOVE_BYTES, True),
        ({"http_status": 400}, history.RETRY_ABOVE_BYTES, True),
        ({"http_status": 400}, history.RETRY_ABOVE_BYTES - 1, False),
        ({"http_status": 400, "rejection": "invalid"}, 5_000_000, False),
        ({"http_status": 404}, 5_000_000, False),
        (None, 5_000_000, False),
    ],
)
def test_which_rejections_are_retried_compacted(details, size, retry):
    error = FrameFlowError(ErrorCode.PROVIDER_REQUEST_FAILED, "x", status_code=502, details=details)
    assert history.should_retry_compacted(error, size) is retry
    other = FrameFlowError(ErrorCode.PROVIDER_UNREACHABLE, "x", status_code=502, details=details)
    assert not history.should_retry_compacted(other, size)


@pytest.mark.parametrize(
    ("status", "body", "rejection"),
    [
        (400, b"", None),
        (400, (b'{"error": {"message": "The input token count (1200000) exceeds the maximum '
               b'number of tokens allowed (1048576)."}}'), "too_large"),
        (400, b'{"error": {"message": "models/nope is not found for API version v1beta"}}',
         "invalid"),
        (400, b'{"error": {"message": "Invalid API token"}}', "invalid"),
        (400, b'{"error": {"message": "max_tokens is too large: 100000"}}', "invalid"),
        (400, (b'{"error": {"message": "This model\'s maximum context length is 8192 tokens. '
               b'However, you requested 9000 tokens."}}'), "too_large"),
        (400, b'{"error": {"message": "Request too large for this model"}}', "too_large"),
        (400, b'{"error": {"message": "Too many tokens in the prompt"}}', "too_large"),
        (400, b'{"error": {"message": "Something about a token"}}', None),
        (413, b"", "too_large"),
        (422, b"context too long", None),  # only a 400/413 body is classified
    ],
)
def test_rejected_request_reports_its_status_and_why(app_context, status, body, rejection):
    view = _connect(app_context, "openai_chat_completions")

    def provider(_request):
        return httpx.Response(status, content=body)

    with pytest.raises(FrameFlowError) as exc:
        generate_turn(app_context, view.id, MESSAGES, TOOLS, transport=httpx.MockTransport(provider))
    assert exc.value.code == ErrorCode.PROVIDER_REQUEST_FAILED
    assert exc.value.message == f"API request rejected (HTTP {status})"
    expected = {"http_status": status}
    if rejection is not None:
        expected["rejection"] = rejection
    assert exc.value.details == expected


# --- the coordinator ---


def _rejected(**details):
    return FrameFlowError(
        ErrorCode.PROVIDER_REQUEST_FAILED, "API request rejected (HTTP 400)", status_code=502,
        details={"http_status": 400, **details},
    )


class _Provider:
    def __init__(self, *items):
        self.items, self.requests = list(items), []

    def __call__(self, _ctx, _conn, messages, _tools, **_options):
        self.requests.append(copy.deepcopy(messages))
        item = self.items.pop(0) if self.items else AITurn(
            {"role": "assistant", "content": "Done"}, [], {}
        )
        if isinstance(item, Exception):
            raise item
        return item


def _worker(ctx, provider, messages):
    worker = _coordinator(ctx, provider)
    worker.initial_context = lambda *_: copy.deepcopy(messages)
    return worker


def _saved_messages(ctx, run_id):
    row = ctx.db.connection().execute(
        "SELECT checkpoint FROM ai_runs WHERE id=?", (run_id,)
    ).fetchone()
    return json.loads(row["checkpoint"])["messages"]


def test_a_rejected_large_request_is_retried_once_compacted(
    run_context, source_with_active_set, project, caplog
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    messages = _long_history()
    provider = _Provider(_rejected())
    with caplog.at_level("INFO", logger="frameflow.ai.coordinator"):
        _drain(_worker(ctx, provider, messages))
    run = runs.get_run(ctx, project.id, view.id)
    assert run.state == "completed" and run.turn_count == 1  # a rejected request is not billed
    first, second = provider.requests
    _assert_paired(messages, first)
    _assert_paired(messages, second)
    assert "superseded" in _content(first, "s1")  # already compacted before the first try
    assert history.text_bytes(second) < history.text_bytes(first) * 0.9
    assert "compaction=superseded" in caplog.text and "compaction=aggressive" in caplog.text
    # The durable history keeps every result in full.
    saved = _saved_messages(ctx, view.id)
    assert _content(saved, "s1") == _content(messages, "s1")


def test_a_second_rejection_fails_the_run_as_before(run_context, source_with_active_set, project):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    provider = _Provider(_rejected(), _rejected())
    _drain(_worker(ctx, provider, _long_history()))
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.error_detail) == ("failed", "API request rejected (HTTP 400)")
    assert len(provider.requests) == 2


@pytest.mark.parametrize(
    "error",
    [
        _rejected(rejection="invalid"),
        FrameFlowError(
            ErrorCode.PROVIDER_REQUEST_FAILED, "API request rejected (HTTP 404)",
            status_code=502, details={"http_status": 404},
        ),
    ],
)
def test_other_rejections_are_not_retried(run_context, source_with_active_set, project, error):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    provider = _Provider(error)
    _drain(_worker(ctx, provider, _long_history()))
    assert runs.get_run(ctx, project.id, view.id).state == "failed"
    assert len(provider.requests) == 1


def test_a_small_rejected_request_is_not_retried(run_context, source_with_active_set, project):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    provider = _Provider(_rejected())
    _drain(_coordinator(ctx, provider))
    assert runs.get_run(ctx, project.id, view.id).state == "failed"
    assert len(provider.requests) == 1


def test_other_provider_errors_keep_their_retry_schedule(
    run_context, source_with_active_set, project
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    provider = _Provider(FrameFlowError(ErrorCode.PROVIDER_UNREACHABLE, "Offline", status_code=502))
    _drain(_worker(ctx, provider, _long_history()))
    run = runs.get_run(ctx, project.id, view.id)
    assert (run.state, run.retry_code) == ("queued", "PROVIDER_UNREACHABLE")
    assert len(provider.requests) == 1
