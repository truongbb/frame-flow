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
    "name or service not known",
    "nodename nor servname",
    "connection reset",
    "connection refused",
    "getaddrinfo",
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
    text = stderr.lower()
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
    if any(p in text for p in _NETWORK):
        code = ErrorCode.SOURCE_NETWORK_ERROR
        return SourceFailure(
            code, _MESSAGES[code], "Check the internet connection and retry.", detail
        )
    code = ErrorCode.SOURCE_EXTRACTOR_FAILED
    return SourceFailure(code, _MESSAGES[code], "Update yt-dlp in Settings and retry.", detail)
