from types import SimpleNamespace
from typing import Any

import pytest
from frameflow.errors import ErrorCode
from frameflow.jobs.policy import (
    auto_retry_plan,
    automatic_retries_exhausted,
    exhausted_detail,
    retry_plan_for_history,
)
from frameflow.media.sources.errors import classify_ytdlp_failure


def _attempts(*codes: str) -> list[Any]:
    return [SimpleNamespace(attempt_number=i + 1, state="failed", error_code=code) for i, code in enumerate(codes)]


def test_network_download_has_ten_bounded_retries() -> None:
    plans = [auto_retry_plan("SOURCE_NETWORK_ERROR", same_code_failures=i, attempts=i, max_attempts=4) for i in range(1, 11)]
    assert all(plan is not None for plan in plans)
    delays = [plan.delay_s for plan in plans if plan is not None]
    assert delays == [10.0, 30.0, 60.0, 120.0, 180.0, 300.0, 300.0, 300.0, 300.0, 300.0]
    assert auto_retry_plan(
        "SOURCE_NETWORK_ERROR", same_code_failures=11, attempts=11, max_attempts=4
    ) is None


def test_network_retry_history_stops_after_eleven_total_attempts() -> None:
    plan = retry_plan_for_history(
        _attempts(*(["SOURCE_NETWORK_ERROR"] * 10)),
        max_attempts=4,
    )
    assert plan is not None and plan.delay_s == 300.0 and plan.message.endswith("(10/10)")
    assert retry_plan_for_history(
        _attempts(*(["SOURCE_NETWORK_ERROR"] * 11)), max_attempts=4
    ) is None


def test_long_tail_is_limited_to_network_download_failures() -> None:
    assert auto_retry_plan("SOURCE_AUTH_REQUIRED", same_code_failures=1, attempts=1, max_attempts=6) is None
    assert auto_retry_plan("SOURCE_UNAVAILABLE", same_code_failures=1, attempts=1, max_attempts=6) is None
    rate = auto_retry_plan("SOURCE_RATE_LIMITED", same_code_failures=1, attempts=1, max_attempts=6)
    assert rate is not None and rate.delay_s == 120.0


def test_legacy_download_budget_extends_only_for_network_errors() -> None:
    plan = auto_retry_plan("SOURCE_NETWORK_ERROR", same_code_failures=4, attempts=4, max_attempts=4)
    assert plan is not None and plan.delay_s == 120.0 and plan.message.endswith("(4/10)")
    assert auto_retry_plan("SOURCE_AUTH_REQUIRED", same_code_failures=4, attempts=4, max_attempts=4) is None
    assert auto_retry_plan("DATABASE_BUSY", same_code_failures=4, attempts=4, max_attempts=4) is None
    assert auto_retry_plan("SIDECAR_INTERRUPTED", same_code_failures=4, attempts=4, max_attempts=4) is None


def test_exhausted_retries_are_counted_without_app_restarts() -> None:
    net, cut = "SOURCE_NETWORK_ERROR", "SIDECAR_INTERRUPTED"

    def made(*codes: str, after: int = 0) -> int:
        return automatic_retries_exhausted(_attempts(*codes), max_attempts=4, after_attempt=after)

    assert made(*[net] * 11) == 10
    assert made(*[net] * 5, cut, *[net] * 6) == 10
    assert made(*[net] * 10) == 0  # the tenth retry is still due
    assert made("SOURCE_RATE_LIMITED", "SOURCE_RATE_LIMITED") == 1
    assert made("SOURCE_AUTH_REQUIRED") == 0
    assert made(net, "SOURCE_AUTH_REQUIRED") == 0
    assert made(*[net] * 3, *[net] * 11, after=3) == 10


def test_exhausted_detail_wording() -> None:
    assert exhausted_detail("Timed out.", 10) == "Timed out. Stopped after 10 automatic retries"
    assert exhausted_detail(None, 1) == "Stopped after 1 automatic retry"


@pytest.mark.parametrize(
    "error",
    [
        "Unable to download webpage: HTTP Error 500: Internal Server Error (caused by <HTTPError 500>)",
        "Unable to download webpage: HTTP Error 503",
        "unable to download video data: HTTP Error 522: <none>",
        "unable to download video data: HTTP Error 408: Request Timeout",
        "Unable to download webpage: The read operation timed out",
        "Unable to download webpage: [Errno 54] Connection reset by peer",
        "Unable to download webpage: [Errno 65] No route to host",
        "Unable to download webpage: <urlopen error [Errno 50] Network is down>",
        "Unable to download webpage: [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol",
        "Failed to perform, curl: (6) Could not resolve host: v.douyin.com",
        "Failed to perform, curl: (56) Recv failure: Operation timed out",
        "HTTPSConnection(host='vt.tiktok.com', port=443): Failed to resolve 'vt.tiktok.com'",
        "[frameflow:rednote] Unable to download webpage: <urlopen error Connection aborted.>",
        "Did not get any data blocks",
        "1024 bytes read, 4096 more expected",
    ],
)
def test_transient_failures_are_network_errors(error: str) -> None:
    assert classify_ytdlp_failure(f"ERROR: {error}", had_cookies=False).code == "SOURCE_NETWORK_ERROR"


@pytest.mark.parametrize(
    "error,code",
    [
        ("HTTP Error 404: Not Found", "SOURCE_UNAVAILABLE"),
        ("HTTP Error 403: Forbidden", "SOURCE_AUTH_REQUIRED"),
        ("HTTP Error 429: Too Many Requests", "SOURCE_RATE_LIMITED"),
        ("HTTP Error 501: Not Implemented", "SOURCE_EXTRACTOR_FAILED"),
        ("Unable to extract player response", "SOURCE_EXTRACTOR_FAILED"),
    ],
)
def test_permanent_failures_are_not_network_errors(error: str, code: str) -> None:
    assert classify_ytdlp_failure(f"ERROR: {error}", had_cookies=False).code == code


@pytest.mark.parametrize("message", [
    "ERROR: curl: (18) Transferred a partial file",
    "ERROR: curl: (35) SSL connect error",
    "ERROR: curl: (52) Empty reply from server",
    "ERROR: curl: (92) HTTP/2 stream was not closed cleanly",
    "ERROR: Response ended prematurely",
    "ERROR: [WinError 10052] Network dropped connection on reset",
])
def test_more_transient_transport_failures_are_retryable(message):
    assert classify_ytdlp_failure(message, had_cookies=False).code == ErrorCode.SOURCE_NETWORK_ERROR


@pytest.mark.parametrize("message", [
    "ERROR: urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed",
    "ERROR: curl: (35) certificate verification failed",
    "ERROR: TLS self-signed certificate; urlopen error",
])
def test_certificate_errors_are_not_hidden_by_generic_network_patterns(message):
    failure = classify_ytdlp_failure(message, had_cookies=False)
    assert failure.code == ErrorCode.SOURCE_EXTRACTOR_FAILED
    assert "TLS verification stays enabled" in failure.suggestion
