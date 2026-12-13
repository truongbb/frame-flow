import httpx
import pytest
from frameflow.domain.localization import ProviderConfig
from frameflow.providers.base import TTSRequest
from frameflow.providers.errors import (
    ProviderHttpError,
    ProviderNotConfigured,
    ProviderResponseInvalid,
)
from frameflow.providers.http import classify_transport_exception
from frameflow.providers.registry import default_registry
from frameflow.providers.tts_azure import (
    AZURE_ADAPTER_SPEC,
    AzureTTS,
    build_ssml,
    endpoint_for,
    validate_azure_options,
)

from localization.fakes import canonical_wav

TIMEOUT = httpx.Timeout(5.0)


def cfg(**options):
    return ProviderConfig(
        provider_id="azure",
        role="tts",
        adapter="azure_tts",
        model=None,
        options=options,
        updated_at="2026-12-11T08:00:00.000Z",
    )


def req(text="xin chào", voice_id="vi-VN-HoaiMyNeural"):
    return TTSRequest(
        provider_id="azure",
        adapter="azure_tts",
        model=None,
        options={},
        voice_id=voice_id,
        text=text,
    )


def mock(seen, body=b"", *, status=200, headers=None):
    def handler(request):
        seen.append(request)
        return httpx.Response(status, content=body, headers=headers or {})

    return httpx.MockTransport(handler)


def mock_raise(exc):
    def handler(request):
        raise exc

    return httpx.MockTransport(handler)


def test_posts_escaped_ssml_to_region_endpoint():
    seen = []
    t = AzureTTS(
        cfg(region="southeastasia"), "k", TIMEOUT, transport=mock(seen, canonical_wav(500))
    )
    audio = t.synthesize(req(text="A & B <ok>"), idempotency_key=None)
    assert str(seen[0].url) == "https://southeastasia.tts.speech.microsoft.com/cognitiveservices/v1"
    assert b"A &amp; B &lt;ok&gt;" in seen[0].content
    assert seen[0].headers["X-Microsoft-OutputFormat"] == "riff-48khz-16bit-mono-pcm"
    assert seen[0].headers["Ocp-Apim-Subscription-Key"] == "k"
    assert seen[0].headers["Content-Type"] == "application/ssml+xml"
    assert seen[0].headers["User-Agent"] == "FrameFlow"
    assert b'<voice name="vi-VN-HoaiMyNeural">' in seen[0].content
    assert audio.container == "wav" and audio.data[:4] == b"RIFF"


def test_non_wav_body_is_tts_audio_invalid():
    t = AzureTTS(cfg(region="eastus"), "k", TIMEOUT, transport=mock([], b"garbage" * 10))
    with pytest.raises(ProviderResponseInvalid) as e:
        t.synthesize(req(), idempotency_key=None)
    assert e.value.code == "TTS_AUDIO_INVALID"
    t = AzureTTS(cfg(region="eastus"), "k", TIMEOUT, transport=mock([], b"RIFF"))
    with pytest.raises(ProviderResponseInvalid):
        t.synthesize(req(), idempotency_key=None)


def test_401_maps_to_auth_failed():
    t = AzureTTS(cfg(region="eastus"), "k", TIMEOUT, transport=mock([], status=401))
    with pytest.raises(ProviderHttpError) as e:
        t.synthesize(req(), idempotency_key=None)
    assert e.value.code == "PROVIDER_AUTH_FAILED"


def test_429_carries_retry_after():
    t = AzureTTS(
        cfg(region="eastus"),
        "k",
        TIMEOUT,
        transport=mock([], status=429, headers={"Retry-After": "3"}),
    )
    with pytest.raises(ProviderHttpError) as e:
        t.synthesize(req(), idempotency_key=None)
    assert e.value.code == "PROVIDER_RATE_LIMITED" and e.value.retry_after_s == 3.0


def test_read_timeout_classifies_after_first_byte():
    t = AzureTTS(cfg(region="eastus"), "k", TIMEOUT, transport=mock_raise(httpx.ReadTimeout("t")))
    with pytest.raises(Exception) as e:
        t.synthesize(req(), idempotency_key=None)
    assert classify_transport_exception(e.value) == "after_first_byte"
    t = AzureTTS(
        cfg(region="eastus"), "k", TIMEOUT, transport=mock_raise(httpx.ConnectError("dns"))
    )
    with pytest.raises(Exception) as e:
        t.synthesize(req(), idempotency_key=None)
    assert classify_transport_exception(e.value) == "before_first_byte"


def test_missing_region_is_not_configured():
    with pytest.raises(ProviderNotConfigured) as e:
        AzureTTS(cfg(), "k", TIMEOUT)
    assert e.value.details["reason"] == "option_missing"


@pytest.mark.parametrize(
    "region",
    [
        "attacker.example/collect?",
        "user@eastus",
        "east/us",
        "eastus:8443",
        "east us",
        "nowhere",
        "EASTUS",
        "",
    ],
)
def test_malicious_region_rejected_before_transport(region):
    seen = []
    with pytest.raises(ProviderNotConfigured):
        AzureTTS(cfg(region=region), "k", TIMEOUT, transport=mock(seen, canonical_wav(10)))
    assert seen == [] and validate_azure_options({"region": region})
    with pytest.raises(ValueError):
        endpoint_for(region)


def test_azure_redirect_never_forwards_provider_key():
    seen = []
    t = AzureTTS(
        cfg(region="eastus"),
        "k",
        TIMEOUT,
        transport=mock(seen, status=302, headers={"Location": "https://attacker.example/collect"}),
    )
    with pytest.raises(ProviderHttpError) as e:
        t.synthesize(req(), idempotency_key=None)
    assert e.value.status == 302 and len(seen) == 1


def test_billing_units_counts_ssml_chars():
    t = AzureTTS(cfg(region="eastus"), "k", TIMEOUT, transport=mock([], canonical_wav(10)))
    r = req(text="x" * 500)
    assert t.billing_units(r) == len(build_ssml(r)) / 1000 and t.billing_units(r) > 0.5


def test_registered_with_region_validation_used_by_settings(
    api_client, project_headers, localization_runtime
):
    spec = default_registry().get("azure_tts")
    assert spec is AZURE_ADAPTER_SPEC and spec.capabilities.billing_unit == "1k_chars"
    assert [v.voice_id for v in spec.capabilities.voices] == [
        "vi-VN-HoaiMyNeural",
        "vi-VN-NamMinhNeural",
    ]
    localization_runtime.registry.register(AZURE_ADAPTER_SPEC)
    item = {
        "provider_id": "azure",
        "role": "tts",
        "adapter": "azure_tts",
        "options": {"region": "evil.example"},
        "daily_cap": 1.0,
        "unit_price": 0.016,
    }
    r = api_client.put("/settings/providers", json={"providers": [item]}, headers=project_headers)
    assert r.status_code == 422 and "providers.0.options.region" in r.json()["field_errors"]
    item["options"] = {"region": "southeastasia"}
    assert (
        api_client.put(
            "/settings/providers", json={"providers": [item]}, headers=project_headers
        ).status_code
        == 200
    )
