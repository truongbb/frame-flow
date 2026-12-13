"""HTTP transport that records whether a failure happened before any request byte left.

DNS, refused connections and TLS handshake failures surface as ConnectError from httpcore
and are classified ``before_first_byte`` (safe to treat as not sent). Every other failure,
including errors while reading the response body, is ``after_first_byte``: the provider may
have received (and billed) the request.

The installed Anthropic SDK is built on ``httpx2`` (a renamed httpx distribution), so the
same recording logic is offered for both ``httpx`` and ``httpx2`` transports.
"""

from __future__ import annotations

from collections.abc import Iterator
from enum import StrEnum

import httpx
import httpx2

_BEFORE_FIRST_BYTE: tuple[type[BaseException], ...] = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.UnsupportedProtocol,
    httpx2.ConnectError,
    httpx2.ConnectTimeout,
    httpx2.PoolTimeout,
    httpx2.UnsupportedProtocol,
)


class TransportPhase(StrEnum):
    before_first_byte = "before_first_byte"
    after_first_byte = "after_first_byte"
    unknown = "unknown"


class TransportFailure(Exception):
    def __init__(self, phase: TransportPhase, cause_name: str) -> None:
        super().__init__(f"Transport failure {cause_name} ({phase.value})")
        self.phase = phase
        self.cause_name = cause_name


def _failure(exc: BaseException, *, sending: bool) -> TransportFailure:
    if isinstance(exc, TransportFailure):
        return exc
    phase = (
        TransportPhase.before_first_byte
        if sending and isinstance(exc, _BEFORE_FIRST_BYTE)
        else TransportPhase.after_first_byte
    )
    return TransportFailure(phase, type(exc).__name__)


def classify_transport_exception(exc: BaseException) -> TransportPhase:
    """Phase of the first TransportFailure in the cause/context chain, else ``unknown``."""
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        current = stack.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, TransportFailure):
            return current.phase
        for nxt in (current.__cause__, current.__context__):
            if nxt is not None:
                stack.append(nxt)
    return TransportPhase.unknown


class _RecordingStream(httpx.SyncByteStream):
    def __init__(self, inner: httpx.SyncByteStream) -> None:
        self._inner = inner

    def __iter__(self) -> Iterator[bytes]:
        try:
            yield from self._inner
        except Exception as exc:
            raise _failure(exc, sending=False) from exc

    def close(self) -> None:
        self._inner.close()


class PhaseRecordingTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport | None = None) -> None:
        self._inner = inner if inner is not None else httpx.HTTPTransport(retries=0)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            response = self._inner.handle_request(request)
        except Exception as exc:
            raise _failure(exc, sending=True) from exc
        stream = response.stream
        assert isinstance(stream, httpx.SyncByteStream)
        return httpx.Response(
            status_code=response.status_code,
            headers=response.headers,
            stream=_RecordingStream(stream),
            extensions=response.extensions,
            request=request,
        )

    def close(self) -> None:
        self._inner.close()


class _RecordingStream2(httpx2.SyncByteStream):
    def __init__(self, inner: httpx2.SyncByteStream) -> None:
        self._inner = inner

    def __iter__(self) -> Iterator[bytes]:
        try:
            yield from self._inner
        except Exception as exc:
            raise _failure(exc, sending=False) from exc

    def close(self) -> None:
        self._inner.close()


class SdkPhaseRecordingTransport(httpx2.BaseTransport):
    """PhaseRecordingTransport for SDKs built on httpx2 (the installed Anthropic SDK)."""

    def __init__(self, inner: httpx2.BaseTransport | None = None) -> None:
        self._inner = inner if inner is not None else httpx2.HTTPTransport(retries=0)

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        try:
            response = self._inner.handle_request(request)
        except Exception as exc:
            raise _failure(exc, sending=True) from exc
        stream = response.stream
        assert isinstance(stream, httpx2.SyncByteStream)
        return httpx2.Response(
            status_code=response.status_code,
            headers=response.headers,
            stream=_RecordingStream2(stream),
            extensions=response.extensions,
            request=request,
        )

    def close(self) -> None:
        self._inner.close()


def _environment_proxies(module: object) -> dict[str, str | None]:
    """httpx disables env-proxy discovery once a custom transport is given; resolve it here."""
    utils = getattr(module, "_utils", None)
    getter = getattr(utils, "get_environment_proxies", None)
    if getter is None:  # pragma: no cover - defensive against httpx internals moving
        return {}
    proxies = getter()
    return dict(proxies) if isinstance(proxies, dict) else {}


def proxy_mounts() -> dict[str, httpx.BaseTransport]:
    mounts: dict[str, httpx.BaseTransport] = {}
    for pattern, url in _environment_proxies(httpx).items():
        inner = httpx.HTTPTransport(retries=0, proxy=url) if url else httpx.HTTPTransport(retries=0)
        mounts[pattern] = PhaseRecordingTransport(inner)
    return mounts


def sdk_proxy_mounts() -> dict[str, httpx2.BaseTransport]:
    mounts: dict[str, httpx2.BaseTransport] = {}
    for pattern, url in _environment_proxies(httpx2).items():
        inner = (
            httpx2.HTTPTransport(retries=0, proxy=url) if url else httpx2.HTTPTransport(retries=0)
        )
        mounts[pattern] = SdkPhaseRecordingTransport(inner)
    return mounts


def make_http_client(
    *, timeout: httpx.Timeout, transport: httpx.BaseTransport | None = None
) -> httpx.Client:
    """No redirects (credentials never follow), system proxies, phase-recording transport."""
    wrapped = (
        transport
        if isinstance(transport, PhaseRecordingTransport)
        else PhaseRecordingTransport(transport)
    )
    # Explicit test transports are used as-is; production clients mount system proxies.
    mounts = proxy_mounts() if transport is None else {}
    return httpx.Client(
        timeout=timeout,
        transport=wrapped,
        mounts=mounts,
        follow_redirects=False,
        trust_env=True,
    )


def to_httpx2_timeout(timeout: httpx.Timeout) -> httpx2.Timeout:
    return httpx2.Timeout(
        connect=timeout.connect, read=timeout.read, write=timeout.write, pool=timeout.pool
    )
