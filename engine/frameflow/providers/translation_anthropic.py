"""Default translation candidate: Anthropic Messages API with structured JSON output.

Task 0 may select another LLM; replace only this module (and its test) with an adapter that
satisfies the same ``Translator`` protocol.

The installed SDK (anthropic 2.x) is built on ``httpx2``; the phase-recording transport is
therefore the httpx2 variant. ``max_retries=0`` is mandatory: an SDK retry would resend a
possibly billed request without a ledger row.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

import anthropic
import httpx
import httpx2
from anthropic.types import MessageParam, OutputConfigParam

from frameflow.domain.hashing import canonical_json, sha256_bytes
from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.errors import ErrorCode
from frameflow.media.localization.translation import SUPPORTED_PROMPT_REVISIONS
from frameflow.providers.base import (
    AdapterCapabilities,
    TranslatedItem,
    TranslationRequest,
    TranslationResponse,
)
from frameflow.providers.errors import ProviderHttpError, ProviderResponseInvalid
from frameflow.providers.http import (
    SdkPhaseRecordingTransport,
    sdk_proxy_mounts,
    to_httpx2_timeout,
)
from frameflow.providers.registry import AdapterSpec

DEFAULT_MODEL = "claude-opus-5-5"
API_BASE_URL = "https://api.anthropic.com"
MAX_TOKENS = 16000
EFFORT_VALUES = ("low", "medium", "high", "xhigh", "max")
DEFAULT_EFFORT = "medium"

TRANSLATION_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "translations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
                "required": ["id", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["translations"],
    "additionalProperties": False,
}

ANTHROPIC_CAPABILITIES = AdapterCapabilities(
    role=ProviderRole.translation,
    billing_unit="1k_tokens",
    supports_idempotency_key=False,
    option_keys=["effort"],
    option_defaults={"effort": DEFAULT_EFFORT},
    default_model=DEFAULT_MODEL,
    voices=[],
    max_segments_per_request=30,
)


def validate_anthropic_options(options: Mapping[str, str]) -> dict[str, list[str]]:
    effort = options.get("effort")
    if effort is not None and effort not in EFFORT_VALUES:
        return {"effort": [f"Must be one of {', '.join(EFFORT_VALUES)}"]}
    return {}


def _user_payload(request: TranslationRequest) -> bytes:
    data = request.model_dump(mode="json")
    return canonical_json(
        {
            k: data[k]
            for k in (
                "mode",
                "source_language",
                "target_language",
                "glossary",
                "context_before",
                "items",
                "context_after",
            )
        }
    )


def _system_prompt(request: TranslationRequest) -> str:
    return SUPPORTED_PROMPT_REVISIONS[request.prompt_revision]


def _retry_after(response: httpx2.Response) -> float | None:
    value = response.headers.get("retry-after")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _invalid(reason: str) -> ProviderResponseInvalid:
    return ProviderResponseInvalid(ErrorCode.TRANSLATION_RESPONSE_INVALID, reason=reason)


class AnthropicTranslator:
    capabilities = ANTHROPIC_CAPABILITIES

    def __init__(
        self,
        config: ProviderConfig,
        api_key: str,
        timeout: httpx.Timeout,
        *,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self._config = config
        sdk_timeout = to_httpx2_timeout(timeout)
        self._client = anthropic.Anthropic(
            api_key=api_key,
            base_url=API_BASE_URL,  # never taken from the environment
            max_retries=0,
            timeout=sdk_timeout,
            http_client=anthropic.DefaultHttpxClient(
                transport=SdkPhaseRecordingTransport(transport),
                mounts=sdk_proxy_mounts() if transport is None else {},
                timeout=sdk_timeout,
                follow_redirects=False,
            ),
        )

    def billing_units(self, request: TranslationRequest) -> float:
        user = _user_payload(request)
        system = _system_prompt(request).encode("utf-8")
        return (len(user) + len(system) + MAX_TOKENS) / 1000

    def translate(
        self, request: TranslationRequest, *, idempotency_key: str | None
    ) -> TranslationResponse:
        effort = request.options.get("effort", DEFAULT_EFFORT)
        output_config: OutputConfigParam = {
            "format": {"type": "json_schema", "schema": TRANSLATION_SCHEMA},
            "effort": "medium",
        }
        for value in EFFORT_VALUES:
            if value == effort:
                output_config["effort"] = value  # type: ignore[typeddict-item]  # allowlisted
        messages: list[MessageParam] = [
            {"role": "user", "content": _user_payload(request).decode("utf-8")}
        ]
        try:
            message = self._client.messages.create(
                model=request.model or self._config.model or DEFAULT_MODEL,
                max_tokens=MAX_TOKENS,
                system=_system_prompt(request),
                messages=messages,
                output_config=output_config,
            )
        except anthropic.APIStatusError as exc:
            # Drop the SDK exception (it carries the provider's error body) from the chain.
            raise ProviderHttpError(
                exc.status_code, retry_after_s=_retry_after(exc.response)
            ) from None
        if message.stop_reason != "end_turn":
            raise _invalid("stop_reason")
        text = next((b.text for b in message.content if b.type == "text"), None)
        if text is None:
            raise _invalid("not_json")
        try:
            parsed = json.loads(text)
        except ValueError:
            raise _invalid("not_json") from None
        rows = parsed.get("translations") if isinstance(parsed, dict) else None
        if not isinstance(rows, list) or not all(
            isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("text"), str)
            for r in rows
        ):
            raise _invalid("not_json")
        return TranslationResponse(
            items=[TranslatedItem(segment_id=r["id"], text=r["text"]) for r in rows],
            body_sha256=sha256_bytes(text.encode("utf-8")),
            model_reported=message.model,
        )


def _build(config: ProviderConfig, secret: str, timeout: httpx.Timeout) -> AnthropicTranslator:
    return AnthropicTranslator(config, secret, timeout)


ANTHROPIC_ADAPTER_SPEC = AdapterSpec(
    adapter="anthropic_structured",
    capabilities=ANTHROPIC_CAPABILITIES,
    build=_build,
    validate_options=validate_anthropic_options,
)
