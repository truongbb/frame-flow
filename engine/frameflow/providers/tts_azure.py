"""Default Vietnamese TTS candidate: Azure AI Speech REST (Task 0 may replace this module).

The endpoint is built only from an allowlisted public-cloud region identifier and is checked
again before the key is attached. Redirects are never followed, so the key cannot be
forwarded to another host.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING
from xml.sax.saxutils import escape, quoteattr

import httpx

from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.errors import ErrorCode
from frameflow.providers.base import AdapterCapabilities, TTSAudio, TTSRequest, VoiceOption
from frameflow.providers.errors import (
    ProviderHttpError,
    ProviderNotConfigured,
    ProviderResponseInvalid,
)
from frameflow.providers.http import make_http_client
from frameflow.providers.registry import AdapterSpec

if TYPE_CHECKING:
    from frameflow.jobs.handlers import CancelToken

OUTPUT_FORMAT = "riff-48khz-16bit-mono-pcm"
# Speech-supported public-cloud regions; update after provider verification. No free-form URL.
AZURE_PUBLIC_REGIONS = frozenset(
    {
        "southeastasia",
        "eastasia",
        "eastus",
        "eastus2",
        "westus",
        "westus2",
        "westus3",
        "westeurope",
        "northeurope",
        "uksouth",
        "australiaeast",
        "japaneast",
        "koreacentral",
        "centralindia",
        "canadacentral",
        "brazilsouth",
        "francecentral",
        "germanywestcentral",
        "swedencentral",
        "switzerlandnorth",
        "southafricanorth",
        "uaenorth",
    }
)

AZURE_CAPABILITIES = AdapterCapabilities(
    role=ProviderRole.tts,
    billing_unit="1k_chars",
    supports_idempotency_key=False,
    option_keys=["region"],
    default_model=None,
    voices=[
        VoiceOption(voice_id="vi-VN-HoaiMyNeural", label="Hoài My", gender="female"),
        VoiceOption(voice_id="vi-VN-NamMinhNeural", label="Nam Minh", gender="male"),
    ],
    max_segments_per_request=None,
)


def validate_azure_options(options: Mapping[str, str]) -> dict[str, list[str]]:
    region = options.get("region")
    if region is None:
        return {"region": ["Required"]}
    if region not in AZURE_PUBLIC_REGIONS:
        return {"region": ["Unknown Azure Speech region"]}
    return {}


def endpoint_for(region: str) -> str:
    if region not in AZURE_PUBLIC_REGIONS:
        raise ValueError("Unknown Azure Speech region")
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    parsed = httpx.URL(url)
    if (
        parsed.scheme != "https"
        or parsed.host != f"{region}.tts.speech.microsoft.com"
        or parsed.port not in (None, 443)
        or parsed.userinfo
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Azure endpoint failed validation")
    return url


def build_ssml(request: TTSRequest) -> str:
    return (
        f'<speak version="1.0" xml:lang="{request.language}">'
        f"<voice name={quoteattr(request.voice_id)}>{escape(request.text)}</voice></speak>"
    )


class AzureTTS:
    capabilities = AZURE_CAPABILITIES

    def __init__(
        self,
        config: ProviderConfig,
        api_key: str,
        timeout: httpx.Timeout,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        region = config.options.get("region")
        if region is None:
            raise ProviderNotConfigured(provider_id=config.provider_id, reason="option_missing")
        try:
            self._url = endpoint_for(region)
        except ValueError:
            raise ProviderNotConfigured(
                provider_id=config.provider_id, reason="invalid_options"
            ) from None
        self._key = api_key
        self._client = make_http_client(timeout=timeout, transport=transport)

    def billing_units(self, request: TTSRequest) -> float:
        return len(build_ssml(request)) / 1000

    def synthesize(
        self,
        request: TTSRequest,
        *,
        idempotency_key: str | None,
        cancel: CancelToken | None = None,  # one HTTP call: nothing to interrupt
    ) -> TTSAudio:
        response = self._client.post(
            self._url,
            content=build_ssml(request).encode("utf-8"),
            headers={
                "Ocp-Apim-Subscription-Key": self._key,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": OUTPUT_FORMAT,
                "User-Agent": "FrameFlow",
            },
        )
        if not response.is_success:
            retry = response.headers.get("retry-after")
            try:
                retry_after = float(retry) if retry is not None else None
            except ValueError:
                retry_after = None
            response.close()
            raise ProviderHttpError(response.status_code, retry_after_s=retry_after)
        data = response.content
        if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            raise ProviderResponseInvalid(ErrorCode.TTS_AUDIO_INVALID, reason="not_wav")
        return TTSAudio(data=data, container="wav", body_sha256=sha256_bytes(data))


def _build(config: ProviderConfig, secret: str, timeout: httpx.Timeout) -> AzureTTS:
    return AzureTTS(config, secret, timeout)


AZURE_ADAPTER_SPEC = AdapterSpec(
    adapter="azure_tts",
    capabilities=AZURE_CAPABILITIES,
    build=_build,
    validate_options=validate_azure_options,
)
