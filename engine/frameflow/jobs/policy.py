"""Error classification for worker outcomes and UI affordances (M5)."""

from __future__ import annotations

from typing import Literal

from frameflow.errors import ErrorCode

ErrorClass = Literal["retryable", "needs_user_action", "terminal"]

AUTO_RETRY_CODES: frozenset[ErrorCode] = frozenset(
    {ErrorCode.SIDECAR_INTERRUPTED, ErrorCode.DATABASE_BUSY}
)

NEEDS_USER_ACTION_CODES: frozenset[ErrorCode] = frozenset(
    {
        ErrorCode.SOURCE_AUTH_REQUIRED,
        ErrorCode.SOURCE_RATE_LIMITED,
        ErrorCode.SPEND_CAP_REACHED,
        ErrorCode.SPEND_PRICE_UNKNOWN,
        ErrorCode.SPEND_LIMIT_UNSET,
        ErrorCode.PROVIDER_OUTCOME_UNKNOWN,
        ErrorCode.DEPENDENCIES_STALE,
        ErrorCode.ARTIFACT_MISSING,
        ErrorCode.ENCODER_UNAVAILABLE,
        ErrorCode.FFMPEG_UNAVAILABLE,
        ErrorCode.MODEL_NOT_INSTALLED,
        ErrorCode.LOCAL_PROVIDER_UNAVAILABLE,
        ErrorCode.LOCAL_MODEL_MISSING,
        ErrorCode.TTS_LOCAL_OOM,
    }
)


def classify_error(code: str | None) -> ErrorClass | None:
    if code is None:
        return None
    if code in AUTO_RETRY_CODES:
        return "retryable"
    if code in NEEDS_USER_ACTION_CODES:
        return "needs_user_action"
    return "terminal"
