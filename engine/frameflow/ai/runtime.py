"""Bounded, single-attempt provider requests and synthetic capability probes."""

from __future__ import annotations

import base64
import io
import json
import logging
import math
import os
import re
import ssl
import threading
import time
import wave
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
from frameflow.ai import usage
from frameflow.ai.connections import (
    get_connection,
    normalize_base_url,
    record_probe,
    request_snapshot,
    require_key,
    validate_api_key,
)
from frameflow.ai.contracts import AITurn
from frameflow.ai.protocols import generation_request, parse_turn
from frameflow.api.context import AppContext
from frameflow.api.schemas.ai_connections import (
    AIConnectionView,
    AIModelsDraft,
    AIModelView,
    AIProtocol,
    ProbeStatus,
)
from frameflow.errors import AttemptFenceRejected, ErrorCode, FrameFlowError, ValidationFailed

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_REQUEST_BYTES = 20 * 1024 * 1024
MAX_MODEL_PAGES = 8
# Provider requests allowed at once per connection, across all runs; each beyond it waits.
DEFAULT_MAX_CONCURRENT_REQUESTS = 8
MAX_CONCURRENT_REQUESTS_ENV = "FRAMEFLOW_AI_MAX_CONCURRENT_REQUESTS"
_MAX_CONCURRENT_REQUESTS_CAP = 64
_SLOT_POLL_S = 0.25
_SLOT_LOG_AFTER_S = 1.0
log = logging.getLogger(__name__)
_slots: dict[str, threading.BoundedSemaphore] = {}
_slots_lock = threading.Lock()
_stop_check: ContextVar[Callable[[], bool] | None] = ContextVar("frameflow_ai_stop", default=None)


def _request_error(code: ErrorCode, message: str, status_code: int) -> FrameFlowError:
    return FrameFlowError(code, message, status_code=status_code)


def _retry_after_s(value: str | None) -> float | None:
    """Seconds a ``Retry-After`` header asks to wait (delta-seconds or an HTTP date)."""
    if not value or not value.strip():
        return None
    text = value.strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            seconds = when.timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    if not math.isfinite(seconds):
        return None
    return max(0.0, seconds)


# A 502 that comes back faster than this never reached a model turn (a proxy or gateway refused
# it); a slow one may be an upstream failure after the model already ran and billed.
_FAST_FAILURE_S = 3.0
# A dead host must fail fast, however long a reply may take.
_CONNECT_TIMEOUT_S = 15.0
# Client-side codes that describe a passing condition: request timeout, conflict with a request
# in progress, locked, too early, and 499 (Gemini CANCELLED). The same request can succeed later.
_TRANSIENT_STATUSES = frozenset({408, 409, 423, 425, 499})


# How much of a rejected request's body is read to tell "too large" from "invalid setting". It
# is only classified, never logged or kept: it may echo prompt content.
_MAX_ERROR_BODY_BYTES = 8 * 1024
# Anchored phrases: a bare "token", "context" or "maximum" also appears in setting errors such as
# "Invalid API token" or "max_tokens is too large", which no smaller history can fix.
_TOO_LARGE = re.compile(
    r"context length|context window|too many tokens|request too large|payload too large|"
    r"maximum context|exceeds? the maximum number of tokens|prompt is too long"
)
_INVALID_SETTING = re.compile(
    r"api[ _-]?(?:key|token)|invalid[ _-]?token|max[_ -]?(?:output[_ -]?|completion[_ -]?)?tokens|"
    r"\bmodel\b.{0,60}(?:not found|not exist|not supported|unsupported|unavailable)|"
    r"(?:unknown|invalid|unsupported) model|not found|not supported|unsupported|"
    r"unknown (?:name|field)|signature|permission|location|region"
)


def _error_body(response: httpx.Response) -> str | None:
    """The first bytes of an error body, only to be classified or parsed for numbers."""
    raw = bytearray()
    try:
        for chunk in response.iter_bytes():
            raw.extend(chunk[: _MAX_ERROR_BODY_BYTES - len(raw)])
            if len(raw) >= _MAX_ERROR_BODY_BYTES:
                break
    except (httpx.HTTPError, ValueError):
        return None
    return raw.decode("utf-8", "replace")


def _rejection(response: httpx.Response) -> str | None:
    """Why a 400/413 was refused: "too_large", "invalid" (a setting) or None when unclear."""
    if response.status_code == 413:
        return "too_large"
    body = _error_body(response)
    if body is None:
        return None
    text = body.lower()
    if _INVALID_SETTING.search(text):
        return "invalid"
    if _TOO_LARGE.search(text):
        return "too_large"
    return None


def _failed_request(
    status: int,
    paid: bool,
    headers: Mapping[str, str] | None = None,
    elapsed_s: float | None = None,
    rejection: str | None = None,
) -> FrameFlowError:
    if status in (401, 403):
        return _request_error(ErrorCode.PROVIDER_AUTH_FAILED, "API credential rejected", 401)
    if status == 402:
        # Payment is owed: waiting does not help, so the run must not retry on its own.
        return FrameFlowError(
            ErrorCode.PROVIDER_RATE_LIMITED,
            "API quota or rate limit reached",
            status_code=429,
            details={"auto_retry": False},
        )
    if status == 429:
        retry_after = _retry_after_s(headers.get("retry-after") if headers else None)
        return FrameFlowError(
            ErrorCode.PROVIDER_RATE_LIMITED,
            "API quota or rate limit reached",
            status_code=429,
            details={"retry_after_s": retry_after} if retry_after is not None else None,
        )
    if paid and status in (502, 503):
        # 503 means the service refused the request. A 502 is only trusted when it was fast or
        # carries Retry-After: proxies also answer 502 after the upstream processed the call.
        has_retry_after = _retry_after_s(headers.get("retry-after") if headers else None) is not None
        fast = elapsed_s is not None and elapsed_s < _FAST_FAILURE_S
        if status == 503 or fast or has_retry_after:
            return FrameFlowError(
                ErrorCode.PROVIDER_OUTCOME_UNKNOWN,
                "The model request outcome is unknown. Check provider usage before retrying.",
                status_code=502,
                details={"not_processed": True},
            )
    if 300 <= status < 400:
        return _request_error(
            ErrorCode.PROVIDER_REQUEST_FAILED, "The API endpoint returned a redirect", 502
        )
    if status >= 500 or status in _TRANSIENT_STATUSES:
        if paid:
            return _unknown_outcome()
        return _request_error(ErrorCode.PROVIDER_UNREACHABLE, "API endpoint unavailable", 502)
    # The status (and for a 400/413 why it was refused) lets the run retry once with a smaller
    # history when the request may have overflowed the model's context window.
    details: dict[str, Any] = {"http_status": status}
    if rejection is not None:
        details["rejection"] = rejection
    return FrameFlowError(
        ErrorCode.PROVIDER_REQUEST_FAILED,
        f"API request rejected (HTTP {status})",
        status_code=502,
        details=details,
    )


def _certificate_rejected(error: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen and len(seen) < 8:
        if isinstance(current, ssl.SSLCertVerificationError):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def _unknown_outcome() -> FrameFlowError:
    return _request_error(
        ErrorCode.PROVIDER_OUTCOME_UNKNOWN,
        "The model request outcome is unknown. Check provider usage before retrying.",
        502,
    )


def _contains_secret(value: object, key: str) -> bool:
    if isinstance(value, str):
        if len(key) >= 8:
            return key in value
        return re.search(rf"(?<!\w){re.escape(key)}(?!\w)", value) is not None
    if isinstance(value, dict):
        return any(_contains_secret(k, key) or _contains_secret(v, key) for k, v in value.items())
    if isinstance(value, list):
        return any(_contains_secret(item, key) for item in value)
    return False


@dataclass(frozen=True)
class _DraftEndpoint:
    protocol: AIProtocol
    base_url: str
    timeout_s: float


def _record_usage(connection_id: str, response: httpx.Response) -> None:
    """Keep the quota numbers of a provider response; a failure here never breaks the request."""
    try:
        body = _error_body(response) if response.status_code == 429 else None
        usage.record_response(connection_id, response.headers, response.status_code, body)
    except Exception:  # a bookkeeping failure must not fail an AI request
        log.debug("Could not record the provider quota snapshot", exc_info=True)


def _request_json(
    connection: AIConnectionView | _DraftEndpoint,
    key: str | None,
    method: str,
    url: str,
    *,
    transport: httpx.BaseTransport | None = None,
    body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    connection_id: str | None = None,
) -> dict[str, Any]:
    paid = method == "POST"
    headers = {"Accept": "application/json"}
    if key:
        if connection.protocol == "gemini_native":
            headers["x-goog-api-key"] = key
        elif connection.protocol == "anthropic_messages":
            headers["x-api-key"] = key
            headers["anthropic-version"] = "2023-06-01"
        else:
            headers["Authorization"] = f"Bearer {key}"
    request_bytes = None
    if body is not None:
        try:
            request_bytes = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError):
            raise ValidationFailed("Invalid AI request payload") from None
        if len(request_bytes) > MAX_REQUEST_BYTES:
            raise ValidationFailed("AI request exceeded the inline evidence size limit")
        headers["Content-Type"] = "application/json"
    started = time.monotonic()
    status: int | None = None
    response_bytes = 0
    try:
        with (
            httpx.Client(
                timeout=httpx.Timeout(
                    connection.timeout_s, connect=min(connection.timeout_s, _CONNECT_TIMEOUT_S)
                ),
                follow_redirects=False,
                trust_env=False,
                transport=transport,
            ) as client,
            client.stream(
                method, url, headers=headers, content=request_bytes, params=params
            ) as response,
        ):
            status = response.status_code
            if connection_id is not None:
                _record_usage(connection_id, response)
            if not response.is_success:
                elapsed = time.monotonic() - started
                rejection = _rejection(response) if status in (400, 413) else None
                raise _failed_request(status, paid, response.headers, elapsed, rejection)
            raw = bytearray()
            for chunk in response.iter_bytes():
                response_bytes += len(chunk)
                if len(raw) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise ValueError
                raw.extend(chunk)
            data = json.loads(raw)
            if not isinstance(data, dict) or (key and _contains_secret(data, key)):
                raise ValueError
            return data
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        if _certificate_rejected(error):
            # Waiting does not fix a bad certificate: pause at once instead of retrying.
            raise FrameFlowError(
                ErrorCode.PROVIDER_UNREACHABLE,
                "The API endpoint's certificate could not be verified",
                status_code=502,
                details={"auto_retry": False},
            ) from None
        raise _request_error(
            ErrorCode.PROVIDER_UNREACHABLE, "Could not connect to the API endpoint", 502
        ) from None
    except (httpx.HTTPError, ValueError, UnicodeError, RecursionError) as error:
        if paid:
            unknown = _unknown_outcome()
            if isinstance(error, httpx.ReadTimeout):
                unknown.details = {"timed_out_s": connection.timeout_s}
            raise unknown from None
        raise _request_error(
            ErrorCode.PROVIDER_REQUEST_FAILED, "Could not read the API response", 502
        ) from None
    finally:
        # Timing and sizes distinguish provider latency from local tool work without
        # logging endpoints, credentials, prompts, media, or provider response content.
        log.info(
            "AI provider request protocol=%s method=%s status=%s elapsed_ms=%d "
            "request_bytes=%d response_bytes=%d",
            connection.protocol,
            method,
            status if status is not None else "unavailable",
            max(0, round((time.monotonic() - started) * 1000)),
            len(request_bytes or b""),
            response_bytes,
        )


def _max_concurrent_requests() -> int:
    """The per-connection limit: the environment variable when valid, else the default."""
    try:
        value = int(os.environ.get(MAX_CONCURRENT_REQUESTS_ENV, ""))
    except ValueError:
        return DEFAULT_MAX_CONCURRENT_REQUESTS
    return min(value, _MAX_CONCURRENT_REQUESTS_CAP) if value >= 1 else DEFAULT_MAX_CONCURRENT_REQUESTS


def _slots_for(connection_id: str) -> threading.BoundedSemaphore:
    with _slots_lock:
        slots = _slots.get(connection_id)
        if slots is None:
            slots = _slots[connection_id] = threading.BoundedSemaphore(_max_concurrent_requests())
        return slots


def reset_request_slots() -> None:
    """Forget the limits (tests, or after the environment variable changed).

    Requests still holding a slot release the semaphore they took, so none is lost.
    """
    with _slots_lock:
        _slots.clear()


@contextmanager
def stop_check(should_stop: Callable[[], bool] | None) -> Iterator[None]:
    """Let a request that waits for a slot in this context give up once ``should_stop`` is true."""
    token = _stop_check.set(should_stop)
    try:
        yield
    finally:
        _stop_check.reset(token)


@contextmanager
def _request_slot(connection_id: str) -> Iterator[None]:
    """One of the connection's request slots, shared by every run in the process.

    Many runs (and their parallel evidence chunks) can ask at once; a provider answers a flood
    with HTTP 429. Only the HTTP call holds a slot, never anything that waits for another
    slot, so this cannot deadlock. The time spent waiting is not part of the request timeout.
    """
    slots = _slots_for(connection_id)
    should_stop = _stop_check.get()
    waited_from = perf_counter()
    while not slots.acquire(timeout=_SLOT_POLL_S):
        if should_stop is not None and should_stop():
            raise AttemptFenceRejected("The AI run stopped while waiting for a request slot")
    waited = perf_counter() - waited_from
    if waited > _SLOT_LOG_AFTER_S:
        log.info("AI request waited %.1f s for a connection slot", waited)
    try:
        yield
    finally:
        slots.release()


def generate_turn(
    ctx: AppContext,
    connection_id: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    expected_revision: int | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout_s: int | None = None,
) -> AITurn:
    connection, key = request_snapshot(ctx, connection_id, expected_revision)
    if timeout_s is not None:
        if type(timeout_s) is not int or not 1 <= timeout_s <= 300:
            raise ValidationFailed("AI request timeout must be between 1 and 300 seconds")
        connection = connection.model_copy(update={"timeout_s": timeout_s})
    url, body = generation_request(connection, messages, tools)
    with _request_slot(connection_id):
        data = _request_json(
            connection, key, "POST", url, body=body, transport=transport, connection_id=connection_id
        )
    return parse_turn(connection, data)


def list_models(
    ctx: AppContext, connection_id: str, *, transport: httpx.BaseTransport | None = None
) -> list[AIModelView]:
    connection, key = request_snapshot(ctx, connection_id, None)
    return _fetch_models(connection, key, transport)


def list_draft_models(
    draft: AIModelsDraft, *, transport: httpx.BaseTransport | None = None
) -> list[AIModelView]:
    """Models of an unsaved connection: only the key it carries, never a stored one."""
    key = draft.api_key.get_secret_value() if draft.api_key is not None else None
    if key is not None:
        validate_api_key(key)
    base_url = normalize_base_url(draft.base_url, draft.protocol)
    require_key(base_url, key)
    return _fetch_models(_DraftEndpoint(draft.protocol, base_url, draft.timeout_s), key, transport)


def _fetch_models(
    connection: AIConnectionView | _DraftEndpoint,
    key: str | None,
    transport: httpx.BaseTransport | None,
) -> list[AIModelView]:
    native = connection.protocol == "gemini_native"
    found: dict[str, AIModelView] = {}
    page_token = None
    for _ in range(MAX_MODEL_PAGES):
        data = _request_json(
            connection,
            key,
            "GET",
            f"{connection.base_url}/models",
            transport=transport,
            params={"pageToken": page_token} if page_token else None,
        )
        entries = data.get("models" if native else "data")
        if not isinstance(entries, list):
            raise _request_error(
                ErrorCode.PROVIDER_REQUEST_FAILED, "The API did not return a model list", 502
            )
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            model_id = entry.get("name" if native else "id")
            if not isinstance(model_id, str) or not model_id:
                continue
            if native:
                methods = entry.get("supportedGenerationMethods")
                if isinstance(methods, list) and "generateContent" not in methods:
                    continue
                model_id = model_id.removeprefix("models/")
            label = entry.get("displayName")
            found[model_id] = AIModelView(
                id=model_id, label=label if isinstance(label, str) and label else model_id
            )
        next_page = data.get("nextPageToken") if native else None
        if not isinstance(next_page, str) or not next_page or next_page == page_token:
            break
        page_token = next_page
    return sorted(found.values(), key=lambda item: item.id)


def _probe_status(error: FrameFlowError) -> ProbeStatus:
    if error.code == ErrorCode.PROVIDER_AUTH_FAILED:
        return "auth_failed"
    if error.code == ErrorCode.PROVIDER_RATE_LIMITED:
        return "rate_limited"
    if error.code == ErrorCode.PROVIDER_UNREACHABLE:
        return "unreachable"
    return "failed"


def _user_message(content: str | list[dict[str, Any]]) -> dict[str, Any]:
    return {"role": "user", "content": content}


def _media_fixture(kind: str) -> dict[str, Any]:
    if kind == "image":
        # A synthetic red PNG that contains no user data.
        return {
            "type": "image",
            "mime_type": "image/png",
            "data_base64": (
                "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAANUlEQVR4nO3QsQ0AMAzDsLT/"
                "/9yeoCkbeYAN6LzZdZf3x0GSKEmUJEoSJYmSREmiJFGSaMoHo8QBPwYSAhsAAAAASUVORK5CYII="
            ),
        }
    if kind == "video":
        # One frame of solid red, encoded as H.264 MP4. No project content.
        return {
            "type": "video",
            "mime_type": "video/mp4",
            "data_base64": (
                "AAAAJGZ0eXBpc29tAAACAGlzb21pc282aXNvMmF2YzFtcDQxAAAC7W1vb3YAAABsbXZoZAAAAAAA"
                "AAAAAAAAAAAAA+gAAAAAAAEAAAEAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAQAAAAAAAAAA"
                "AAAAAAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAAAHwdHJhawAAAFx0a2hkAAAA"
                "AwAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAQAA"
                "AAAAAAAAAAAAAAAAQAAAAAAgAAAAIAAAAAABjG1kaWEAAAAgbWRoZAAAAAAAAAAAAAAAAAAAQAAA"
                "AAAAVcQAAAAAAC1oZGxyAAAAAAAAAAB2aWRlAAAAAAAAAAAAAAAAVmlkZW9IYW5kbGVyAAAAATdt"
                "aW5mAAAAFHZtaGQAAAABAAAAAAAAAAAAAAAkZGluZgAAABxkcmVmAAAAAAAAAAEAAAAMdXJsIAAA"
                "AAEAAAD3c3RibAAAAKtzdHNkAAAAAAAAAAEAAACbYXZjMQAAAAAAAAABAAAAAAAAAAAAAAAAAAAA"
                "AAAgACAASAAAAEgAAAAAAAAAARRMYXZjNjMuMS4xMDIgbGlieDI2NAAAAAAAAAAAAAAAABj//wAA"
                "ADVhdmNDAWQACv/hABhnZAAKrNlJbARAAAADAEAAAAMAg8SJZYABAAZo6+PLIsD9+PgAAAAAEHBh"
                "c3AAAAABAAAAAQAAABBzdHRzAAAAAAAAAAAAAAAQc3RzYwAAAAAAAAAAAAAAFHN0c3oAAAAAAAAA"
                "AAAAAAAAAAAQc3RjbwAAAAAAAAAAAAAAKG12ZXgAAAAgdHJleAAAAAAAAAABAAAAAQAAAAAAAAAA"
                "AAAAAAAAAGF1ZHRhAAAAWW1ldGEAAAAAAAAAIWhkbHIAAAAAAAAAAG1kaXJhcHBsAAAAAAAAAAAA"
                "AAAALGlsc3QAAAAkqXRvbwAAABxkYXRhAAAAAQAAAABMYXZmNjMuMS4xMDIAAABwbW9vZgAAABBt"
                "ZmhkAAAAAAAAAAEAAABYdHJhZgAAACR0ZmhkAAAAOQAAAAEAAAAAAAADEQAAQAAAAAAfAQEAAAAA"
                "ABR0ZmR0AQAAAAAAAAAAAAAAAAAAGHRydW4AAAAFAAAAAQAAAHgCAAAAAAAAJ21kYXQAAAAbZYiE"
                "ABX//uzPfgU2aOYvw/FFc458deN7oQ//AAAAQ21mcmEAAAArdGZyYQEAAAAAAAABAAAAAAAAAAEA"
                "AAAAAAAAAAAAAAAAAAMRAQEBAAAAEG1mcm8AAAAAAAAAQw=="
            ),
        }
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x00\x00" * 8000)
    return {
        "type": "audio",
        "mime_type": "audio/wav",
        "data_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
    }


def refresh_usage(
    ctx: AppContext, connection_id: str, *, transport: httpx.BaseTransport | None = None
) -> str | None:
    """One tiny request through ``generate_turn``, so the provider's quota headers are captured.

    Whatever the provider answers (even a 429) is recorded by ``generate_turn``; a failure is
    not an error here, the caller reads the snapshot afterwards.
    """
    try:
        generate_turn(
            ctx,
            connection_id,
            [_user_message("Reply with one word: ready.")],
            [],
            transport=transport,
            timeout_s=30,
        )
    except FrameFlowError as error:
        if error.code in (ErrorCode.NOT_FOUND, ErrorCode.REVISION_CONFLICT):
            raise
        log.info("Quota check request failed: %s", error.code)
        # A 429 still told us the quota numbers: that check did its job.
        return None if error.code == ErrorCode.PROVIDER_RATE_LIMITED else str(error.code)
    return None


def probe_connection(
    ctx: AppContext, connection_id: str, *, transport: httpx.BaseTransport | None = None
) -> AIConnectionView:
    """Probe each exposed adapter capability without sending project data."""
    connection = get_connection(ctx, connection_id)
    capabilities: dict[str, bool | None] = dict.fromkeys(
        ("text", "tools", "continuation", "image", "audio", "video", "usage")
    )
    if connection.protocol in ("openai_chat_completions", "anthropic_messages"):
        capabilities["video"] = False

    def turn(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> AITurn:
        result = generate_turn(
            ctx, connection_id, messages, tools, connection.revision, transport=transport
        )
        capabilities["usage"] = bool(result.usage) or bool(capabilities["usage"])
        return result

    def record(status: ProbeStatus, detail: str | None = None) -> AIConnectionView:
        if detail and connection.protocol == "gemini_native" and status == "failed":
            detail = f"{detail}. If this is an OpenAI-compatible /v1 gateway, select that protocol."
        return record_probe(ctx, connection_id, connection.revision, capabilities, status, detail)

    # Only explicit request rejection is evidence of a missing capability. Transient
    # auth/quota/network/unknown-outcome errors stop further paid probe requests.
    try:
        result = turn([_user_message("Reply with one word: ready.")], [])
        capabilities["text"] = bool(result.assistant_message.get("content"))
    except FrameFlowError as error:
        if error.code == ErrorCode.PROVIDER_REQUEST_FAILED:
            capabilities["text"] = False
        elif error.code in (ErrorCode.NOT_FOUND, ErrorCode.REVISION_CONFLICT):
            raise
        return record(_probe_status(error), error.message)

    probe_tool = {
        "name": "frameflow_probe",
        "description": "Returns a random verification string for the connection check.",
        "parameters": {"type": "object", "properties": {}},
    }
    history = [_user_message("Call frameflow_probe, then repeat its verification string exactly.")]
    try:
        response = turn(history, [probe_tool])
        capabilities["tools"] = (
            len(response.tool_calls) == 1
            and response.tool_calls[0]["name"] == probe_tool["name"]
            and not response.tool_calls[0]["arguments"]
        )
        if capabilities["tools"]:
            call = response.tool_calls[0]
            challenge = f"FRAMEFLOW-{uuid4().hex[:12]}"
            history.extend(
                [
                    response.assistant_message,
                    {
                        "role": "tool",
                        "name": call["name"],
                        "tool_call_id": call["id"],
                        "content": {"verification": challenge},
                    },
                ]
            )
            capabilities["continuation"] = False
            response = turn(history, [probe_tool])
            capabilities["continuation"] = challenge in (
                response.assistant_message["content"] or ""
            )
    except FrameFlowError as error:
        if error.code == ErrorCode.PROVIDER_REQUEST_FAILED:
            if capabilities["tools"] is None:
                capabilities["tools"] = False
        elif error.code in (ErrorCode.NOT_FOUND, ErrorCode.REVISION_CONFLICT):
            raise
        else:
            if capabilities["continuation"] is False:
                capabilities["continuation"] = None
            return record(_probe_status(error), error.message)

    media_checks = [
        ("image", "Reply with the dominant color in this image as one English word.", "red"),
        ("audio", "Reply SILENT if this audio is silent or SOUND if you hear sound.", "silent"),
    ]
    if connection.protocol == "gemini_native":
        media_checks.append(
            ("video", "Reply with the dominant color in this video as one English word.", "red")
        )
    if connection.protocol == "anthropic_messages":
        media_checks = [media_checks[0]]
    for kind, prompt, expected in media_checks:
        try:
            result = turn(
                [
                    _user_message(
                        [
                            {"type": "text", "text": prompt},
                            _media_fixture(kind),
                        ]
                    )
                ],
                [],
            )
            answer = result.assistant_message.get("content") or ""
            capabilities[kind] = answer.strip().strip(".!").casefold() == expected
        except FrameFlowError as error:
            if error.code == ErrorCode.PROVIDER_REQUEST_FAILED:
                capabilities[kind] = False
            elif error.code in (ErrorCode.NOT_FOUND, ErrorCode.REVISION_CONFLICT):
                raise
            else:
                return record(_probe_status(error), error.message)
    return record("ok" if capabilities["text"] else "failed")
