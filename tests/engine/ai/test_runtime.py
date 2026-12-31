import json
import time
from types import SimpleNamespace

import httpx
import pytest
from frameflow.ai.connections import create_connection, set_credential
from frameflow.ai.runtime import (
    generate_turn,
    list_draft_models,
    list_models,
    probe_connection,
)
from frameflow.api.schemas.ai_connections import AIConnectionCreate, AIModelsDraft
from frameflow.errors import ErrorCode, FrameFlowError

KEY = "test-credential-123456789"
MEDIA = [
    {"type": "image", "mime_type": "image/png", "data_base64": "aW1hZ2U="},
    {"type": "audio", "mime_type": "audio/wav", "data_base64": "YXVkaW8="},
]
MESSAGES = [
    {"role": "system", "content": "System instruction"},
    {"role": "user", "content": [{"type": "text", "text": "Inspect this"}, *MEDIA]},
]
TOOLS = [
    {
        "name": "inspect",
        "description": "Inspect the evidence",
        "parameters": {"type": "object", "properties": {"frame": {"type": "integer"}}},
    }
]


def _connect(ctx, protocol="gemini_native"):
    view = create_connection(
        ctx,
        AIConnectionCreate(
            label="Test", protocol=protocol, model="model-test", base_url="https://api.example/v1"
        ),
    )
    return set_credential(ctx, view.id, KEY)


def _native(*parts):
    return httpx.Response(
        200,
        json={
            "candidates": [{"finishReason": "STOP", "content": {"parts": parts}}],
            "usageMetadata": {
                "promptTokenCount": 5,
                "candidatesTokenCount": 1,
                "totalTokenCount": 6,
            },
        },
    )


def test_run_timeout_override_does_not_change_connection(app_context):
    from frameflow.ai.connections import get_connection

    view = _connect(app_context)

    def provider(request):
        assert request.extensions["timeout"]["read"] == 300
        assert request.extensions["timeout"]["connect"] == 15  # a dead host still fails fast
        return _native({"text": "Finished"})

    generate_turn(
        app_context,
        view.id,
        MESSAGES,
        TOOLS,
        view.revision,
        transport=httpx.MockTransport(provider),
        timeout_s=300,
    )
    assert get_connection(app_context, view.id).timeout_s == 60


def test_malformed_success_response_is_tagged_as_received_for_safe_recovery(app_context):
    view = _connect(app_context)

    def provider(_request):
        return _native()

    with pytest.raises(FrameFlowError) as exc:
        generate_turn(app_context, view.id, MESSAGES, TOOLS, transport=httpx.MockTransport(provider))
    assert exc.value.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN
    assert exc.value.details == {
        "response_received": True,
        "auto_retry": True,
        "usage": {"input_tokens": 5, "output_tokens": 1, "total_tokens": 6},
    }


@pytest.mark.parametrize(
    ("protocol", "payload"),
    [
        (
            "openai_chat_completions",
            {
                "choices": [{"finish_reason": "length", "message": {"content": "cut off"}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
            },
        ),
        (
            "gemini_native",
            {
                "candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "cut off"}]}}],
                "usageMetadata": {
                    "promptTokenCount": 3,
                    "candidatesTokenCount": 4,
                    "totalTokenCount": 7,
                },
            },
        ),
    ],
)
def test_truncated_success_response_keeps_usage_for_recovery(app_context, protocol, payload):
    view = _connect(app_context, protocol)

    def provider(_request):
        return httpx.Response(200, json=payload)

    with pytest.raises(FrameFlowError) as exc:
        generate_turn(
            app_context,
            view.id,
            MESSAGES,
            TOOLS,
            transport=httpx.MockTransport(provider),
        )
    assert exc.value.details == {
        "response_received": True,
        "auto_retry": True,
        "usage": {"input_tokens": 3, "output_tokens": 4, "total_tokens": 7},
    }


def test_anthropic_max_tokens_rejects_partial_tools(app_context):
    view = _connect(app_context, "anthropic_messages")
    payload = {
        "stop_reason": "max_tokens",
        "content": [{"type": "tool_use", "id": "call-1", "name": "inspect", "input": {}}],
        "usage": {"input_tokens": 3, "output_tokens": 4},
    }

    with pytest.raises(FrameFlowError) as exc:
        generate_turn(
            app_context,
            view.id,
            [{"role": "user", "content": "Inspect"}],
            TOOLS,
            transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=payload)),
        )
    assert exc.value.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN
    assert exc.value.details == {
        "response_received": True,
        "auto_retry": True,
        "usage": {"input_tokens": 3, "output_tokens": 4},
    }


def test_gemini_preserves_parts_signatures_and_parallel_tool_results(app_context):
    view = _connect(app_context)
    wire_parts = [
        {
            "functionCall": {"name": "inspect", "args": {"frame": 1}},
            "thoughtSignature": "opaque-signature",
        },
        {"functionCall": {"id": "native-id", "name": "inspect", "args": {"frame": 2}}},
    ]
    requests = []

    def provider(request):
        assert str(request.url) == "https://api.example/v1/models/model-test:generateContent"
        assert request.headers["x-goog-api-key"] == KEY
        assert "authorization" not in request.headers
        assert request.extensions["timeout"]["read"] == 60
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return _native(*wire_parts)
        return _native({"text": "Finished"})

    transport = httpx.MockTransport(provider)
    turn = generate_turn(app_context, view.id, MESSAGES, TOOLS, view.revision, transport=transport)
    assert turn.tool_calls[1] == {"id": "native-id", "name": "inspect", "arguments": {"frame": 2}}
    assert turn.usage == {"input_tokens": 5, "output_tokens": 1, "total_tokens": 6}
    tool_messages = [
        {
            "role": "tool",
            "name": call["name"],
            "tool_call_id": call["id"],
            "content": {"success": True},
        }
        for call in turn.tool_calls
    ]
    final = generate_turn(
        app_context,
        view.id,
        [*MESSAGES, turn.assistant_message, *tool_messages],
        TOOLS,
        view.revision,
        transport=transport,
    )
    assert final.assistant_message["content"] == "Finished"
    assert requests[0]["systemInstruction"]["parts"] == [{"text": "System instruction"}]
    assert requests[0]["contents"][0]["parts"][1:] == [
        {"inlineData": {"mimeType": part["mime_type"], "data": part["data_base64"]}}
        for part in MEDIA
    ]
    assert (
        requests[0]["tools"][0]["functionDeclarations"][0]["parametersJsonSchema"]
        == (TOOLS[0]["parameters"])
    )
    assert requests[1]["contents"][1] == {"role": "model", "parts": wire_parts}
    results = requests[1]["contents"][2]["parts"]
    assert results == [
        {"functionResponse": {"name": "inspect", "response": {"success": True}}},
        {"functionResponse": {"name": "inspect", "id": "native-id", "response": {"success": True}}},
    ]


def test_openai_tool_and_media_round_trip(app_context):
    view = _connect(app_context, "openai_chat_completions")
    call = {
        "type": "function",
        "id": "call-1",
        "function": {"name": "inspect", "arguments": '{"frame":7}'},
        "extra_content": {"google": {"thought_signature": "opaque"}},
    }
    requests = []

    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == f"Bearer {KEY}"
        requests.append(json.loads(request.content))
        message = (
            {"content": None, "tool_calls": [call], "reasoning_content": "opaque-history"}
            if len(requests) == 1
            else {"content": "done"}
        )
        return httpx.Response(200, json={"choices": [{"message": message}]})

    transport = httpx.MockTransport(handler)
    result = generate_turn(app_context, view.id, MESSAGES, TOOLS, transport=transport)
    assert result.tool_calls == [{"id": "call-1", "name": "inspect", "arguments": {"frame": 7}}]
    generate_turn(
        app_context,
        view.id,
        [
            *MESSAGES,
            result.assistant_message,
            {"role": "tool", "tool_call_id": "call-1", "name": "inspect", "content": {"ok": True}},
        ],
        TOOLS,
        transport=transport,
    )
    user = requests[0]["messages"][1]["content"]
    assert user[1]["image_url"]["url"] == "data:image/png;base64,aW1hZ2U="
    assert user[2]["input_audio"] == {"format": "wav", "data": "YXVkaW8="}
    assert requests[1]["messages"][2]["tool_calls"] == [call]
    assert requests[1]["messages"][2]["reasoning_content"] == "opaque-history"
    assert json.loads(requests[1]["messages"][3]["content"]) == {"ok": True}


def test_anthropic_messages_round_trip_uses_x_api_key_and_tool_blocks(app_context):
    view = _connect(app_context, "anthropic_messages")
    requests = []

    def handler(request):
        assert str(request.url) == "https://api.example/v1/messages"
        assert request.headers["x-api-key"] == KEY
        assert request.headers["anthropic-version"] == "2023-06-01"
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return httpx.Response(
                200,
                json={
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tool-1",
                            "name": "inspect",
                            "input": {"frame": 1},
                        }
                    ],
                    "stop_reason": "tool_use",
                    "usage": {"input_tokens": 7, "output_tokens": 2},
                },
            )
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "OK"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 9, "output_tokens": 1},
            },
        )

    transport = httpx.MockTransport(handler)
    turn = generate_turn(
        app_context,
        view.id,
        [{"role": "user", "content": "Inspect this"}],
        TOOLS,
        view.revision,
        transport=transport,
    )
    assert turn.tool_calls == [{"id": "tool-1", "name": "inspect", "arguments": {"frame": 1}}]
    final = generate_turn(
        app_context,
        view.id,
        [
            {"role": "user", "content": "Inspect this"},
            turn.assistant_message,
            {"role": "tool", "name": "inspect", "tool_call_id": "tool-1", "content": {"ok": True}},
        ],
        TOOLS,
        view.revision,
        transport=transport,
    )
    assert final.assistant_message["content"] == "OK"
    assert requests[0]["max_tokens"] == 1024
    assert requests[0]["tools"][0]["input_schema"] == TOOLS[0]["parameters"]
    assert requests[1]["messages"][-1]["content"][0]["type"] == "tool_result"


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (302, ErrorCode.PROVIDER_REQUEST_FAILED),
        (401, ErrorCode.PROVIDER_AUTH_FAILED),
        (429, ErrorCode.PROVIDER_RATE_LIMITED),
        (500, ErrorCode.PROVIDER_OUTCOME_UNKNOWN),
        (200, ErrorCode.PROVIDER_OUTCOME_UNKNOWN),
    ],
)
def test_single_request_and_provider_body_is_never_exposed(app_context, status, code):
    view = _connect(app_context)
    attempts = []

    def handler(request):
        attempts.append(request.url.host)
        return httpx.Response(
            status,
            headers={"Location": "https://untrusted.example/"},
            json={"candidates": [{"content": {"parts": [{"text": f"the key is {KEY}"}]}}]},
        )

    with pytest.raises(FrameFlowError) as exc:
        generate_turn(app_context, view.id, MESSAGES, TOOLS, transport=httpx.MockTransport(handler))
    assert exc.value.code == code
    assert KEY not in str(exc.value)
    assert attempts == ["api.example"]


def test_timeout_is_ambiguous_and_stale_revision_never_calls_provider(app_context):
    view = _connect(app_context)
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("provider response timed out")

    transport = httpx.MockTransport(handler)
    with pytest.raises(FrameFlowError) as exc:
        generate_turn(app_context, view.id, MESSAGES, TOOLS, transport=transport)
    assert exc.value.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN
    updated = set_credential(app_context, view.id, "test-credential-rotated")
    assert updated.revision == view.revision + 1
    with pytest.raises(FrameFlowError) as exc:
        generate_turn(app_context, view.id, MESSAGES, TOOLS, view.revision, transport=transport)
    assert exc.value.code == ErrorCode.REVISION_CONFLICT
    assert len(calls) == 1


def test_gemini_models_pagination_stays_on_origin(app_context):
    view = _connect(app_context)

    def handler(request):
        assert request.url.path == "/v1/models"
        assert request.headers["x-goog-api-key"] == KEY
        if request.url.params:
            assert request.url.params["pageToken"] == "https://different.example/token"
            return httpx.Response(200, json={"models": [{"name": "models/second"}]})
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "models/first", "displayName": "First"},
                    {"name": "models/embedding", "supportedGenerationMethods": ["embedContent"]},
                ],
                "nextPageToken": "https://different.example/token",
            },
        )

    models = list_models(app_context, view.id, transport=httpx.MockTransport(handler))
    assert [(model.id, model.label) for model in models] == [
        ("first", "First"),
        ("second", "second"),
    ]


def test_probe_observes_tool_continuation_and_media_independently(app_context):
    view = _connect(app_context)
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if len(bodies) == 1:
            return _native({"text": "ready"})
        if len(bodies) == 2:
            return _native(
                {"functionCall": {"name": "frameflow_probe"}, "thoughtSignature": "signed"}
            )
        parts = body["contents"][-1]["parts"]
        if len(bodies) == 3:
            value = parts[0]["functionResponse"]["response"]["verification"]
            assert body["contents"][-2]["parts"][0]["thoughtSignature"] == "signed"
            return _native({"text": value})
        if parts[1]["inlineData"]["mimeType"] == "image/png":
            return _native({"text": "red"})
        if parts[1]["inlineData"]["mimeType"] == "video/mp4":
            return _native({"text": "red"})
        return httpx.Response(400)

    probed = probe_connection(app_context, view.id, transport=httpx.MockTransport(handler))
    assert len(bodies) == 6
    assert probed.revision == view.revision
    assert probed.probe_status == "ok"
    assert probed.capabilities == {
        "text": True,
        "tools": True,
        "continuation": True,
        "image": True,
        "audio": False,
        "video": True,
        "usage": True,
    }


def test_probe_failure_exposes_safe_provider_detail(app_context):
    view = _connect(app_context)

    def handler(_request):
        return httpx.Response(
            200, content=b"<html>Cloudflare Access</html>", headers={"content-type": "text/html"}
        )

    probed = probe_connection(app_context, view.id, transport=httpx.MockTransport(handler))
    assert probed.probe_status == "failed"
    assert probed.probe_detail is not None
    assert "OpenAI-compatible" in probed.probe_detail
    assert KEY not in probed.probe_detail


def test_list_draft_models_uses_only_the_draft_key(caplog):
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]})

    draft = AIModelsDraft(
        protocol="openai_chat_completions", base_url="https://API.example/", api_key=KEY
    )
    with caplog.at_level("DEBUG"):
        models = list_draft_models(draft, transport=httpx.MockTransport(handler))
    assert [m.id for m in models] == ["a", "b"]
    assert seen == [("https://api.example/v1/models", f"Bearer {KEY}")]
    assert KEY not in caplog.text and KEY not in repr(draft)

    local = AIModelsDraft(protocol="openai_chat_completions", base_url="http://127.0.0.1:9/v1")
    assert list_draft_models(local, transport=httpx.MockTransport(handler))
    assert seen[-1] == ("http://127.0.0.1:9/v1/models", None)


def test_list_draft_models_reports_provider_errors():
    draft = AIModelsDraft(protocol="gemini_native", base_url="https://api.example", api_key=KEY)
    with pytest.raises(FrameFlowError) as error:
        list_draft_models(draft, transport=httpx.MockTransport(lambda _: httpx.Response(401)))
    assert error.value.code == ErrorCode.PROVIDER_AUTH_FAILED


def _call_with(app_context, response):
    view = _connect(app_context)
    with pytest.raises(FrameFlowError) as exc:
        generate_turn(
            app_context,
            view.id,
            MESSAGES,
            TOOLS,
            transport=httpx.MockTransport(lambda request: response),
        )
    return exc.value


class _Time:
    """Clock whose monotonic reading advances by ``step`` on each call."""

    def __init__(self, step: float) -> None:
        self.step, self.value = step, 1000.0

    def monotonic(self) -> float:
        self.value += self.step
        return self.value

    def time(self) -> float:
        return time.time()


def test_503_is_always_marked_not_processed(app_context, monkeypatch):
    monkeypatch.setattr("frameflow.ai.runtime.time", _Time(step=20.0))  # even a slow one
    error = _call_with(app_context, httpx.Response(503))
    assert error.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN
    assert (error.details or {}).get("not_processed") is True


def test_fast_502_is_not_processed_but_a_slow_one_stays_unknown(app_context, monkeypatch):
    monkeypatch.setattr("frameflow.ai.runtime.time", _Time(step=0.5))  # 1 s between readings
    fast = _call_with(app_context, httpx.Response(502))
    assert fast.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN
    assert (fast.details or {}).get("not_processed") is True
    monkeypatch.setattr("frameflow.ai.runtime.time", _Time(step=5.0))  # 10 s
    slow = _call_with(app_context, httpx.Response(502))
    assert slow.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN and not slow.details


def test_slow_502_with_retry_after_is_not_processed(app_context, monkeypatch):
    monkeypatch.setattr("frameflow.ai.runtime.time", _Time(step=5.0))
    error = _call_with(app_context, httpx.Response(502, headers={"Retry-After": "7"}))
    assert (error.details or {}).get("not_processed") is True


@pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.ConnectTimeout("slow")])
def test_connect_failures_are_unreachable_and_retryable(app_context, error):
    view = _connect(app_context)

    def handler(request):
        raise error

    with pytest.raises(FrameFlowError) as exc:
        generate_turn(
            app_context, view.id, MESSAGES, TOOLS, transport=httpx.MockTransport(handler)
        )
    assert exc.value.code == ErrorCode.PROVIDER_UNREACHABLE
    assert not exc.value.details


def test_certificate_failure_is_unreachable_but_never_retried(app_context):
    import ssl

    view = _connect(app_context)

    def handler(request):
        try:
            raise ssl.SSLCertVerificationError("self-signed certificate")
        except ssl.SSLCertVerificationError as cause:
            raise httpx.ConnectError("tls") from cause

    with pytest.raises(FrameFlowError) as exc:
        generate_turn(
            app_context, view.id, MESSAGES, TOOLS, transport=httpx.MockTransport(handler)
        )
    assert exc.value.code == ErrorCode.PROVIDER_UNREACHABLE
    assert exc.value.details == {"auto_retry": False}
    assert "certificate" in exc.value.message


@pytest.mark.parametrize("status", [500, 504, 529, 408, 409, 423, 425, 499])
def test_other_server_statuses_stay_unknown_and_unmarked(app_context, status):
    error = _call_with(app_context, httpx.Response(status))
    assert error.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN
    assert not error.details


@pytest.mark.parametrize("status", [302, 400, 404, 413, 422])
def test_a_rejected_request_is_not_an_unknown_outcome(app_context, status):
    """The same request would be rejected again, so these are not retried as they are.

    The status (and why a 400/413 was refused) lets the run retry once with a smaller history.
    """
    error = _call_with(app_context, httpx.Response(status))
    assert error.code == ErrorCode.PROVIDER_REQUEST_FAILED
    expected = None if status == 302 else {"http_status": status}
    if status == 413:
        expected = {"http_status": 413, "rejection": "too_large"}
    assert error.details == expected


def test_read_timeout_is_unknown_and_reports_the_timeout_used(app_context):
    view = _connect(app_context)

    def handler(request):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(FrameFlowError) as exc:
        generate_turn(
            app_context, view.id, MESSAGES, TOOLS, transport=httpx.MockTransport(handler)
        )
    assert exc.value.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN
    assert exc.value.details == {"timed_out_s": view.timeout_s}


def test_connection_lost_mid_reply_is_unknown(app_context):
    view = _connect(app_context)

    def handler(request):
        raise httpx.RemoteProtocolError("peer closed connection")

    with pytest.raises(FrameFlowError) as exc:
        generate_turn(
            app_context, view.id, MESSAGES, TOOLS, transport=httpx.MockTransport(handler)
        )
    assert exc.value.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN and not exc.value.details


def test_rate_limit_reads_retry_after_seconds_and_http_date(app_context):
    from email.utils import formatdate

    seconds = _call_with(app_context, httpx.Response(429, headers={"Retry-After": "42"}))
    assert seconds.code == ErrorCode.PROVIDER_RATE_LIMITED
    assert (seconds.details or {})["retry_after_s"] == 42
    dated = _call_with(
        app_context,
        httpx.Response(429, headers={"Retry-After": formatdate(time.time() + 120, usegmt=True)}),
    )
    assert 100 < (dated.details or {})["retry_after_s"] <= 120
    for bad in ("soon", "nan", ""):
        error = _call_with(app_context, httpx.Response(429, headers={"Retry-After": bad}))
        assert not error.details
    assert not _call_with(app_context, httpx.Response(429)).details


def test_payment_required_is_never_auto_retried(app_context):
    error = _call_with(app_context, httpx.Response(402, headers={"Retry-After": "5"}))
    assert error.code == ErrorCode.PROVIDER_RATE_LIMITED
    assert (error.details or {}) == {"auto_retry": False}


@pytest.mark.parametrize("status", [200, 503])
def test_request_metrics_report_timing_and_sizes_without_content(
    app_context, monkeypatch, caplog, status
):
    from frameflow.ai import runtime

    view = _connect(app_context)
    ticks = iter([10.0, 10.125, 10.25])
    monkeypatch.setattr(runtime, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    caplog.set_level("INFO", logger="frameflow.ai.runtime")

    def provider(_request):
        return _native({"text": "private-answer"}) if status == 200 else httpx.Response(503)

    if status == 200:
        generate_turn(app_context, view.id, MESSAGES, TOOLS, transport=httpx.MockTransport(provider))
    else:
        with pytest.raises(FrameFlowError):
            generate_turn(app_context, view.id, MESSAGES, TOOLS, transport=httpx.MockTransport(provider))
    text = caplog.text
    assert "AI provider request protocol=gemini_native method=POST" in text
    assert f"status={status}" in text
    assert "elapsed_ms=" in text and "request_bytes=" in text and "response_bytes=" in text
    for hidden in (KEY, "api.example", "private-answer", "System instruction", "aW1hZ2U="):
        assert hidden not in text


@pytest.fixture
def request_slots(monkeypatch):
    from frameflow.ai import runtime

    def limit(value: int | str) -> None:
        monkeypatch.setenv(runtime.MAX_CONCURRENT_REQUESTS_ENV, str(value))
        runtime.reset_request_slots()

    runtime.reset_request_slots()
    yield limit
    runtime.reset_request_slots()


def test_the_request_limit_comes_from_the_environment_with_a_safe_default(
    monkeypatch, request_slots
):
    from frameflow.ai import runtime

    monkeypatch.delenv(runtime.MAX_CONCURRENT_REQUESTS_ENV, raising=False)
    assert runtime._max_concurrent_requests() == runtime.DEFAULT_MAX_CONCURRENT_REQUESTS == 8
    for value, expected in (("3", 3), ("0", 8), ("-2", 8), ("many", 8), ("1000", 64)):
        request_slots(value)
        assert runtime._max_concurrent_requests() == expected


def test_requests_of_several_runs_share_one_connection_limit(
    app_context, request_slots, monkeypatch, caplog
):
    import threading

    from frameflow.ai import runtime

    caplog.set_level("INFO", logger="frameflow.ai.runtime")
    monkeypatch.setattr(runtime, "_SLOT_LOG_AFTER_S", 0.01)
    request_slots(2)
    view = _connect(app_context)
    lock = threading.Lock()
    state = {"active": 0, "peak": 0, "calls": 0}

    def provider(_request):
        with lock:
            state["active"] += 1
            state["calls"] += 1
            state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.05)
        with lock:
            state["active"] -= 1
        return _native({"text": "ok"})

    results: list[str] = []

    def run(_name: str) -> None:  # one thread per request, two "runs" of three each
        turn = generate_turn(
            app_context, view.id, MESSAGES, TOOLS, view.revision,
            transport=httpx.MockTransport(provider),
        )
        with lock:
            results.append(turn.assistant_message["content"])

    threads = [threading.Thread(target=run, args=(f"{r}{n}",)) for r in "ab" for n in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert results == ["ok"] * 6 and state["calls"] == 6
    assert state["peak"] == 2
    assert "waited" in caplog.text and "connection slot" in caplog.text


def test_a_slot_is_released_when_the_request_fails(app_context, request_slots):
    from frameflow.ai.runtime import stop_check

    request_slots(1)
    view = _connect(app_context)
    deadline = time.monotonic() + 10

    def failing(_request):
        raise httpx.ConnectError("refused")

    # A leaked slot would make the second call wait: the deadline turns that into a failure.
    with stop_check(lambda: time.monotonic() > deadline):
        for _ in range(3):
            with pytest.raises(FrameFlowError) as raised:
                generate_turn(
                    app_context, view.id, MESSAGES, TOOLS, view.revision,
                    transport=httpx.MockTransport(failing),
                )
            assert raised.value.code == ErrorCode.PROVIDER_UNREACHABLE


def test_waiting_for_a_slot_ends_when_the_run_is_stopped(app_context, request_slots):
    import threading

    from frameflow.ai.runtime import stop_check
    from frameflow.errors import AttemptFenceRejected

    request_slots(1)
    view = _connect(app_context)
    holding = threading.Event()
    release = threading.Event()
    calls: list[int] = []

    def slow(_request):
        calls.append(1)
        holding.set()
        release.wait(timeout=20)
        return _native({"text": "ok"})

    first = threading.Thread(
        target=lambda: generate_turn(
            app_context, view.id, MESSAGES, TOOLS, view.revision,
            transport=httpx.MockTransport(slow),
        )
    )
    first.start()
    assert holding.wait(timeout=10)
    stopped = threading.Event()
    outcome: list[BaseException] = []

    def second() -> None:
        try:
            with stop_check(stopped.is_set):
                generate_turn(
                    app_context, view.id, MESSAGES, TOOLS, view.revision,
                    transport=httpx.MockTransport(slow),
                )
        except BaseException as error:  # noqa: BLE001 - the test inspects it
            outcome.append(error)

    waiter = threading.Thread(target=second)
    waiter.start()
    waiter.join(timeout=0.5)
    assert waiter.is_alive() and not outcome  # still waiting for the only slot
    stopped.set()
    waiter.join(timeout=10)
    assert not waiter.is_alive()
    assert len(outcome) == 1 and isinstance(outcome[0], AttemptFenceRejected)
    assert len(calls) == 1  # the stopped request never reached the provider
    release.set()
    first.join(timeout=10)
