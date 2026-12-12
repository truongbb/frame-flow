import json

import httpx
import httpx2
import pytest
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.types import new_id
from frameflow.providers.base import TranslatedItem, TranslationItem, TranslationRequest
from frameflow.providers.errors import ProviderHttpError, ProviderResponseInvalid
from frameflow.providers.http import classify_transport_exception
from frameflow.providers.registry import default_registry
from frameflow.providers.translation_anthropic import (
    ANTHROPIC_ADAPTER_SPEC,
    TRANSLATION_SCHEMA,
    AnthropicTranslator,
)

TIMEOUT = httpx.Timeout(5.0)
A = new_id()
CFG = ProviderConfig(
    provider_id="claude",
    role="translation",
    adapter="anthropic_structured",
    model=None,
    updated_at="2026-12-11T08:00:00.000Z",
)
REQ_ONE_ITEM = TranslationRequest(
    provider_id="claude",
    adapter="anthropic_structured",
    model=None,
    options={},
    prompt_revision=1,
    mode="translate",
    glossary=[],
    context_before=[],
    items=[TranslationItem(segment_id=A, source_text="你好", target_syllables=3)],
    context_after=[],
)


def ok_body(payload, *, stop_reason="end_turn"):
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


def mock(seen, body=None, *, status=200, headers=None):
    def handler(request):
        seen.append(request)
        if status != 200:
            return httpx2.Response(
                status,
                json={
                    "type": "error",
                    "error": {"type": "api_error", "message": "PROVIDER-BODY-TEXT"},
                },
                headers=headers or {},
            )
        return httpx2.Response(200, json=body)

    return httpx2.MockTransport(handler)


def mock_raise(exc):
    def handler(request):
        raise exc

    return httpx2.MockTransport(handler)


def test_sends_structured_output_request_and_parses_items():
    seen = []
    t = AnthropicTranslator(
        CFG,
        "sk-test",
        TIMEOUT,
        transport=mock(seen, ok_body({"translations": [{"id": A, "text": "Xin chào"}]})),
    )
    resp = t.translate(REQ_ONE_ITEM, idempotency_key=None)
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == "https://api.anthropic.com/v1/messages"
    assert seen[0].headers["authorization"] == "Bearer sk-test"  # anthropic 2.x auth header
    assert (
        body["model"] == "claude-opus-5-5"
        and body["output_config"]["format"]["type"] == "json_schema"
    )
    assert body["output_config"]["format"]["schema"] == TRANSLATION_SCHEMA
    assert body["output_config"]["effort"] == "medium" and "temperature" not in body
    assert body["max_tokens"] == 16000 and "thinking" not in body
    user = json.loads(body["messages"][0]["content"])
    assert user["items"][0]["segment_id"] == A and user["mode"] == "translate"
    assert resp.items == [TranslatedItem(segment_id=A, text="Xin chào")]
    assert resp.model_reported == "claude-opus-5-5" and len(resp.body_sha256) == 64


def test_configured_model_and_effort_are_used():
    seen = []
    cfg = CFG.model_copy(update={"model": "claude-other", "options": {"effort": "low"}})
    req = REQ_ONE_ITEM.model_copy(update={"model": "claude-other", "options": {"effort": "low"}})
    t = AnthropicTranslator(
        cfg,
        "sk-test",
        TIMEOUT,
        transport=mock(seen, ok_body({"translations": [{"id": A, "text": "x"}]})),
    )
    t.translate(req, idempotency_key=None)
    body = json.loads(seen[0].content)
    assert body["model"] == "claude-other" and body["output_config"]["effort"] == "low"


def test_status_500_raises_provider_http_error_and_is_not_retried():
    seen = []
    t = AnthropicTranslator(CFG, "sk-test", TIMEOUT, transport=mock(seen, status=500))
    with pytest.raises(ProviderHttpError) as e:
        t.translate(REQ_ONE_ITEM, idempotency_key=None)
    assert e.value.status == 500 and len(seen) == 1
    assert e.value.__cause__ is None and "PROVIDER-BODY-TEXT" not in str(e.value)


def test_429_carries_retry_after():
    seen = []
    t = AnthropicTranslator(
        CFG, "sk-test", TIMEOUT, transport=mock(seen, status=429, headers={"retry-after": "7"})
    )
    with pytest.raises(ProviderHttpError) as e:
        t.translate(REQ_ONE_ITEM, idempotency_key=None)
    assert (
        e.value.code == "PROVIDER_RATE_LIMITED" and e.value.retry_after_s == 7.0 and len(seen) == 1
    )


def test_401_is_auth_failed():
    t = AnthropicTranslator(CFG, "sk-test", TIMEOUT, transport=mock([], status=401))
    with pytest.raises(ProviderHttpError) as e:
        t.translate(REQ_ONE_ITEM, idempotency_key=None)
    assert e.value.code == "PROVIDER_AUTH_FAILED"


def test_refusal_stop_reason_is_invalid_response():
    t = AnthropicTranslator(
        CFG,
        "sk-test",
        TIMEOUT,
        transport=mock([], ok_body({"translations": []}, stop_reason="refusal")),
    )
    with pytest.raises(ProviderResponseInvalid) as e:
        t.translate(REQ_ONE_ITEM, idempotency_key=None)
    assert (
        e.value.code == "TRANSLATION_RESPONSE_INVALID"
        and e.value.details["reason"] == "stop_reason"
    )


def test_non_json_text_is_invalid_response():
    body = ok_body({})
    body["content"][0]["text"] = "Here you go: {"
    t = AnthropicTranslator(CFG, "sk-test", TIMEOUT, transport=mock([], body))
    with pytest.raises(ProviderResponseInvalid) as e:
        t.translate(REQ_ONE_ITEM, idempotency_key=None)
    assert e.value.details["reason"] == "not_json"


def test_read_timeout_classifies_after_first_byte():
    t = AnthropicTranslator(CFG, "sk-test", TIMEOUT, transport=mock_raise(httpx2.ReadTimeout("t")))
    with pytest.raises(Exception) as e:
        t.translate(REQ_ONE_ITEM, idempotency_key=None)
    assert classify_transport_exception(e.value) == "after_first_byte"


def test_connect_error_classifies_before_first_byte():
    t = AnthropicTranslator(
        CFG, "sk-test", TIMEOUT, transport=mock_raise(httpx2.ConnectError("dns"))
    )
    with pytest.raises(Exception) as e:
        t.translate(REQ_ONE_ITEM, idempotency_key=None)
    assert classify_transport_exception(e.value) == "before_first_byte"


def test_billing_units_upper_bound_includes_max_tokens():
    seen = []
    t = AnthropicTranslator(
        CFG,
        "sk-test",
        TIMEOUT,
        transport=mock(seen, ok_body({"translations": [{"id": A, "text": "x"}]})),
    )
    units = t.billing_units(REQ_ONE_ITEM)
    t.translate(REQ_ONE_ITEM, idempotency_key=None)
    body = json.loads(seen[0].content)
    sent_bytes = len(body["messages"][0]["content"].encode()) + len(body["system"].encode())
    assert units >= (sent_bytes + 16000) / 1000


def test_api_key_not_in_exception_text():
    for transport in (
        mock([], status=500),
        mock_raise(httpx2.ReadTimeout("t")),
        mock_raise(httpx2.ConnectError("x")),
    ):
        t = AnthropicTranslator(CFG, "sk-test-SECRET", TIMEOUT, transport=transport)
        with pytest.raises(Exception) as e:
            t.translate(REQ_ONE_ITEM, idempotency_key=None)
        assert "sk-test-SECRET" not in str(e.value) and "sk-test-SECRET" not in repr(e.value)


def test_registered_in_default_registry_with_effort_validation():
    spec = default_registry().get("anthropic_structured")
    assert spec is ANTHROPIC_ADAPTER_SPEC
    caps = spec.capabilities
    assert (
        caps.billing_unit,
        caps.supports_idempotency_key,
        caps.option_keys,
        caps.default_model,
    ) == (
        "1k_tokens",
        False,
        ["effort"],
        "claude-opus-5-5",
    )
    assert caps.max_segments_per_request == 30
    assert spec.validate_options({"effort": "extreme"}) and not spec.validate_options(
        {"effort": "high"}
    )
