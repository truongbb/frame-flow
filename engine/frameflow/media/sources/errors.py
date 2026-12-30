"""Classify yt-dlp failures into stable, distinct source error codes."""

from __future__ import annotations

import re
from dataclasses import dataclass

from frameflow.errors import ErrorCode
from frameflow.logging.redaction import redact

AUTH_SUGGESTION = "Import fresh cookies for this platform, or update yt-dlp."
_RULES: tuple[tuple[tuple[str, ...], ErrorCode, str | None], ...] = (
    (
        (
            "fresh cookies",
            "--cookies",
            "cookies-from-browser",
            "login required",
            "log in",
            "sign in",
            "registered users",
            "auth_required",
            "login page",
            "需要登录",
            "请先登录",
            "会员",
        ),
        ErrorCode.SOURCE_AUTH_REQUIRED,
        AUTH_SUGGESTION,
    ),
    (
        ("http error 429", "too many requests", "rate limit", "http error 412", "风控"),
        ErrorCode.SOURCE_RATE_LIMITED,
        "Wait and retry later.",
    ),
    (
        (
            "video unavailable",
            "has been removed",
            "private video",
            "not available in your country",
            "geo restrict",
            "http error 404",
            "note_unavailable",
            "no_video",
            "视频不见了",
            "已删除",
            "不存在",
        ),
        ErrorCode.SOURCE_UNAVAILABLE,
        None,
    ),
)
_NETWORK = (
    "urlopen error",
    "timed out",
    "read timed out",
    "name or service not known",
    "nodename nor servname",
    "temporary failure in name resolution",
    "connection reset",
    "connection refused",
    "connection aborted",
    "connectionreseterror",
    "connection attempt failed",
    "forcibly closed",
    "network is unreachable",
    "remote end closed",
    "incompleteread",
    "getaddrinfo",
    "could not resolve host",
    "failed to resolve",
    "no route to host",
    "network is down",
    "can't assign requested address",
    "failed to establish a new connection",
    "failed to connect",
    "unable to connect to proxy",
    "connection broken",
    "connection closed",
    "connection was reset",
    "recv failure",
    "broken pipe",
    "timeout",
    "unexpected_eof",
    "eof occurred in violation of protocol",
    # The transfer ended early or arrived empty.
    "more expected",
    "the downloaded file is empty",
    "did not get any data blocks",
    "response ended prematurely",
    # Windows socket errors: aborted, reset, timed out, refused, network/host unreachable.
    "winerror 10053",
    "winerror 10054",
    "winerror 10060",
    "winerror 10061",
    "winerror 10051",
    "winerror 10052",
    "winerror 10065",
    "http error 408",
)
# Server-side failures (5xx, including the CDN's 52x) are temporary; the rest mean "never".
_SERVER_ERROR = re.compile(r"http error 5(?!01|05)\d\d\b")
_CURL_TRANSIENT = re.compile(r"curl(?:\s+error)?\s*:?\s*\(?\s*(?:18|35|52|92)\b")
_CERTIFICATE_FAILURES = (
    "certificate_verify_failed", "certificate verify failed", "certificate verification failed",
    "unable to get local issuer certificate", "self-signed certificate", "certificate has expired",
)


@dataclass(frozen=True)
class SourceFailure:
    code: ErrorCode
    message: str
    suggestion: str | None
    detail: str


_MESSAGES = {
    ErrorCode.SOURCE_AUTH_REQUIRED: "The platform requires login or fresh cookies",
    ErrorCode.SOURCE_RATE_LIMITED: "The platform is limiting requests",
    ErrorCode.SOURCE_UNAVAILABLE: "The video is unavailable",
    ErrorCode.SOURCE_NETWORK_ERROR: "The platform could not be reached",
    ErrorCode.SOURCE_EXTRACTOR_FAILED: "yt-dlp could not read this video",
}


def failure_detail(stderr: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("ERROR:")]
    last = errors[-1] if errors else (lines[-1] if lines else "")
    last = re.sub(r"(https?://[^\s\"'<>?]+)\?[^\s\"'<>]*", r"\1", last)
    return redact(last)[:500]


def classify_ytdlp_failure(stderr: str, *, had_cookies: bool) -> SourceFailure:
    # The ERROR: lines say why the run failed. Other lines can mention a network hiccup or a
    # rate limit that yt-dlp retried past (WARNING ... Retrying), so they decide only when
    # there is no ERROR line at all.
    errors = [line.strip() for line in stderr.splitlines() if line.strip().startswith("ERROR:")]
    text = ("\n".join(errors) if errors else stderr).lower()
    detail = failure_detail(stderr)
    for patterns, code, suggestion in _RULES:
        if any(p in text for p in patterns):
            return SourceFailure(code, _MESSAGES[code], suggestion, detail)
    if "http error 403" in text or "403 forbidden" in text:
        return SourceFailure(
            ErrorCode.SOURCE_AUTH_REQUIRED,
            "The video host denied access (HTTP 403)",
            "Open the video in your browser, then import fresh platform cookies in Settings → "
            "Source cookies. Update yt-dlp in Settings → Download tool and retry if access is still denied.",
            detail,
        )
    # Certificate failures are configuration/trust problems, even when wrapped in
    # ``urlopen error``. Repeating them cannot repair trust and must never disable TLS checks.
    if any(p in text for p in _CERTIFICATE_FAILURES):
        code = ErrorCode.SOURCE_EXTRACTOR_FAILED
        return SourceFailure(
            code, "Could not verify the video host's TLS certificate",
            "Check the system clock and certificate trust, or update yt-dlp. TLS verification stays enabled.",
            detail,
        )
    if any(p in text for p in _NETWORK) or _SERVER_ERROR.search(text) or _CURL_TRANSIENT.search(text):
        code = ErrorCode.SOURCE_NETWORK_ERROR
        return SourceFailure(
            code, _MESSAGES[code], "Check the internet connection and retry.", detail
        )
    code = ErrorCode.SOURCE_EXTRACTOR_FAILED
    return SourceFailure(code, _MESSAGES[code], "Update yt-dlp in Settings and retry.", detail)
