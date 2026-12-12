import httpx
import pytest
from frameflow.domain.types import new_id
from frameflow.providers.base import (
    ContextLine,
    GlossaryEntry,
    TranslationItem,
    TranslationRequest,
)
from frameflow.providers.errors import (
    ProviderHttpError,
    ProviderNotConfigured,
    map_http_status,
)
from frameflow.providers.http import (
    PhaseRecordingTransport,
    TransportFailure,
    TransportPhase,
    classify_transport_exception,
    make_http_client,
)


def raise_(exc):
    def handler(request):
        raise exc

    return handler


@pytest.mark.parametrize(
    "exc,phase",
    [
        (httpx.ConnectError("[Errno 8] nodename nor servname provided"), "before_first_byte"),
        (httpx.ConnectError("connection refused"), "before_first_byte"),
        (httpx.ConnectTimeout("connect timed out"), "before_first_byte"),
        (httpx.PoolTimeout("pool"), "before_first_byte"),
        (httpx.WriteError("broken pipe"), "after_first_byte"),
        (httpx.ReadTimeout("read timed out"), "after_first_byte"),
        (httpx.RemoteProtocolError("server disconnected"), "after_first_byte"),
        (RuntimeError("weird"), "after_first_byte"),
    ],
)
def test_transport_maps_httpx_errors_to_phase(exc, phase):
    client = make_http_client(
        timeout=httpx.Timeout(2.0),
        transport=PhaseRecordingTransport(httpx.MockTransport(raise_(exc))),
    )
    with pytest.raises(TransportFailure) as e:
        client.post("https://provider.test/x", content=b"{}")
    assert e.value.phase == phase and classify_transport_exception(e.value) == phase


def test_error_while_reading_body_is_after_first_byte():
    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield b"partial"
            raise httpx.ReadError("reset")

    client = make_http_client(
        timeout=httpx.Timeout(2.0),
        transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=Broken())),
    )
    with pytest.raises(TransportFailure) as e:
        client.get("https://provider.test/x")
    assert e.value.phase == "after_first_byte"


def test_classify_walks_wrapped_exception_chain():
    try:
        try:
            raise TransportFailure(TransportPhase.before_first_byte, "ConnectError")
        except TransportFailure as inner:
            raise RuntimeError("sdk wrapper") from inner
    except RuntimeError as outer:
        assert classify_transport_exception(outer) == "before_first_byte"


def test_classify_walks_implicit_context():
    try:
        try:
            raise TransportFailure(TransportPhase.after_first_byte, "ReadError")
        except TransportFailure:
            raise ValueError("during handling")
    except ValueError as outer:
        assert classify_transport_exception(outer) == "after_first_byte"


def test_unrelated_exception_classifies_unknown():
    assert classify_transport_exception(ValueError("x")) == "unknown"


def test_real_refused_loopback_port_is_before_first_byte(unused_tcp_port):
    client = make_http_client(timeout=httpx.Timeout(2.0))
    with pytest.raises(TransportFailure) as e:
        client.post(f"http://127.0.0.1:{unused_tcp_port}/x", content=b"{}")
    assert e.value.phase == "before_first_byte"


def test_real_tls_handshake_failure_is_before_first_byte(plaintext_loopback_server):
    port, _seen = plaintext_loopback_server
    client = make_http_client(timeout=httpx.Timeout(2.0))
    with pytest.raises(TransportFailure) as e:
        client.post(f"https://127.0.0.1:{port}/x", content=b'{"secret-body": 1}')
    assert e.value.phase == "before_first_byte"


def test_real_server_closing_after_reading_request_is_after_first_byte(close_after_read_server):
    port, seen = close_after_read_server
    client = make_http_client(timeout=httpx.Timeout(2.0))
    with pytest.raises(TransportFailure) as e:
        client.post(f"http://127.0.0.1:{port}/x", content=b"{}")
    assert e.value.phase == "after_first_byte"
    assert seen and seen[0].startswith(b"POST /x")


def test_redirects_are_not_followed():
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(302, headers={"location": "https://attacker.example/collect"})

    client = make_http_client(timeout=httpx.Timeout(2.0), transport=httpx.MockTransport(handler))
    assert client.post("https://provider.test/x").status_code == 302 and len(seen) == 1


def test_status_mapping():
    assert map_http_status(429) == "PROVIDER_RATE_LIMITED"
    assert (
        map_http_status(401) == "PROVIDER_AUTH_FAILED"
        and map_http_status(403) == "PROVIDER_AUTH_FAILED"
    )
    assert map_http_status(500) == "PROVIDER_REQUEST_FAILED"
    e = ProviderHttpError(429, retry_after_s=3.0)
    assert e.code == "PROVIDER_RATE_LIMITED" and e.retryable and e.retry_after_s == 3.0
    n = ProviderNotConfigured(provider_id="p", reason="key_missing")
    assert n.status_code == 409 and n.details == {"provider_id": "p", "reason": "key_missing"}


A = new_id()


def _req(**kw):
    values = {
        "provider_id": "llm-test",
        "adapter": "fake_llm",
        "model": "m1",
        "options": {},
        "prompt_revision": 1,
        "mode": "translate",
        "glossary": [GlossaryEntry(source="王总", target="Sếp Vương")],
        "context_before": [ContextLine(source_text="前")],
        "items": [TranslationItem(segment_id=A, source_text="你好", target_syllables=4)],
        "context_after": [ContextLine(source_text="后")],
    }
    values.update(kw)
    return TranslationRequest(**values)


def test_translation_request_hash_changes_with_context_glossary_and_budget():
    base = _req().request_hash()
    assert _req().request_hash() == base
    assert _req(context_before=[ContextLine(source_text="别")]).request_hash() != base
    assert _req(context_after=[]).request_hash() != base
    assert _req(glossary=[]).request_hash() != base
    assert (
        _req(
            items=[TranslationItem(segment_id=A, source_text="你好", target_syllables=5)]
        ).request_hash()
        != base
    )
    assert _req(model="m2").request_hash() != base
    assert _req(prompt_revision=2).request_hash() != base
    assert _req(options={"effort": "low"}).request_hash() != base
