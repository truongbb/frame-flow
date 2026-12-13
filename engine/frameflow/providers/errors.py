"""Typed provider failures. Messages never carry keys or provider response bodies."""

from __future__ import annotations

from typing import Literal

from frameflow.errors import ErrorCode, FrameFlowError


def map_http_status(status: int) -> ErrorCode:
    if status == 429:
        return ErrorCode.PROVIDER_RATE_LIMITED
    if status in (401, 403):
        return ErrorCode.PROVIDER_AUTH_FAILED
    return ErrorCode.PROVIDER_REQUEST_FAILED


class ProviderNotConfigured(FrameFlowError):
    def __init__(
        self, message: str = "The provider is not configured", *, provider_id: str, reason: str
    ) -> None:
        super().__init__(
            ErrorCode.PROVIDER_NOT_CONFIGURED,
            message,
            status_code=409,
            details={"provider_id": provider_id, "reason": reason},
        )
        self.provider_id, self.reason = provider_id, reason


class ProviderHttpError(FrameFlowError):
    """The provider answered with an error status (the request may have been billed)."""

    def __init__(self, status: int, *, retry_after_s: float | None = None) -> None:
        code = map_http_status(status)
        super().__init__(
            code,
            f"The provider answered with HTTP {status}",
            status_code=502,
            retryable=code == ErrorCode.PROVIDER_RATE_LIMITED,
            details={"status": status, "retry_after_s": retry_after_s},
        )
        self.status, self.retry_after_s = status, retry_after_s


class ProviderResponseInvalid(FrameFlowError):
    def __init__(
        self,
        code: Literal[ErrorCode.TRANSLATION_RESPONSE_INVALID, ErrorCode.TTS_AUDIO_INVALID],
        *,
        reason: str,
        message: str = "The provider response was not usable",
    ) -> None:
        super().__init__(code, message, status_code=502, details={"reason": reason})
        self.reason = reason


class ProviderUnreachable(FrameFlowError):
    """The request provably never left the machine."""

    def __init__(self, message: str = "The provider could not be reached") -> None:
        super().__init__(ErrorCode.PROVIDER_UNREACHABLE, message, status_code=502, retryable=True)


class ProviderOutcomeUnknown(FrameFlowError):
    """The request may have reached the provider; it is never resent without consent."""

    def __init__(
        self, message: str = "The provider request outcome is unknown; it may have been charged"
    ) -> None:
        super().__init__(ErrorCode.PROVIDER_OUTCOME_UNKNOWN, message, status_code=502)
