"""Provider quota numbers: header families, Gemini 429 bodies, the per-connection snapshot."""

import json
from datetime import UTC, datetime

import httpx
import pytest
from frameflow.ai import runtime, usage
from frameflow.ai.connections import create_connection, set_credential
from frameflow.ai.runtime import generate_turn
from frameflow.api.schemas.ai_connections import AIConnectionCreate
from frameflow.db.repositories.workflow import put_workflow_settings
from frameflow.domain.workflow import WorkflowSettings

NOW = datetime(2026, 12, 31, 10, 0, 0, tzinfo=UTC)
KEY = "test-credential-123456789"
MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.fixture(autouse=True)
def _clean():
    usage.reset_snapshots()
    yield
    usage.reset_snapshots()


def test_openai_headers_give_requests_and_tokens_with_reset_times():
    snap = usage.parse_rate_headers(
        {
            "X-RateLimit-Limit-Requests": "500",
            "x-ratelimit-remaining-requests": "499",
            "x-ratelimit-reset-requests": "1m30s",
            "x-ratelimit-limit-tokens": "30000",
            "x-ratelimit-remaining-tokens": "29000",
            "x-ratelimit-reset-tokens": "120ms",
        },
        NOW,
    )
    assert snap.kind == "openai" and snap.reported
    assert snap.requests == usage.QuotaLimit(500, 499, "2026-12-31T10:01:30Z")
    assert snap.tokens == usage.QuotaLimit(30000, 29000, "2026-12-31T10:00:00Z")


def test_anthropic_headers():
    snap = usage.parse_rate_headers(
        {
            "anthropic-ratelimit-requests-limit": "50",
            "anthropic-ratelimit-requests-remaining": "7",
            "anthropic-ratelimit-requests-reset": "2026-12-31T10:05:00Z",
            "anthropic-ratelimit-input-tokens-limit": "40000",
            "anthropic-ratelimit-input-tokens-remaining": "100",
            "anthropic-ratelimit-input-tokens-reset": "2026-12-31T10:06:00Z",
        },
        NOW,
    )
    assert snap.kind == "anthropic"
    assert snap.requests == usage.QuotaLimit(50, 7, "2026-12-31T10:05:00Z")
    assert snap.tokens == usage.QuotaLimit(40000, 100, "2026-12-31T10:06:00Z")


def test_codex_primary_and_secondary_windows():
    snap = usage.parse_rate_headers(
        {
            "x-codex-primary-used-percent": "38",
            "x-codex-primary-window-minutes": "300",
            "x-codex-primary-reset-after-seconds": "3600",
            "x-codex-secondary-used-percent": "20.5",
            "x-codex-secondary-window-minutes": "10080",
            "x-codex-secondary-reset-after-seconds": "86400",
        },
        NOW,
    )
    assert snap.kind == "codex"
    assert snap.windows == (
        usage.QuotaWindow("primary", 38.0, 300, "2026-12-31T11:00:00Z"),
        usage.QuotaWindow("secondary", 20.5, 10080, "2027-01-01T10:00:00Z"),
    )


def test_retry_after_seconds_and_http_date():
    snap = usage.parse_rate_headers({"Retry-After": "30"}, NOW)
    assert snap.kind == "retry_after" and snap.retry_after_s == 30
    assert snap.retry_at == "2026-12-31T10:00:30Z"
    dated = usage.parse_rate_headers({"retry-after": "Thu, 31 Dec 2026 10:02:00 GMT"}, NOW)
    assert dated.retry_after_s == 120


def test_no_rate_headers_report_nothing():
    snap = usage.parse_rate_headers({"content-type": "application/json", "retry-after": "soon"}, NOW)
    assert not snap.reported and snap.kind is None


GEMINI_429 = {
    "error": {
        "code": 429,
        "message": "secret prompt text must never be kept",
        "details": [
            {
                "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [
                    {
                        "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                        "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                    }
                ],
            },
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"},
        ],
    }
}


def test_gemini_429_body_gives_retry_delay_and_quota_ids_only():
    snap = usage.parse_gemini_quota_body(json.dumps(GEMINI_429), NOW)
    assert snap.kind == "gemini" and snap.retry_after_s == 34
    assert snap.retry_at == "2026-12-31T10:00:34Z"
    assert snap.quota_ids == ("GenerateRequestsPerDayPerProjectPerModel-FreeTier",)
    assert "secret" not in repr(snap)


def test_gemini_body_without_quota_details_or_not_json_is_empty():
    assert not usage.parse_gemini_quota_body("not json", NOW).reported
    assert not usage.parse_gemini_quota_body('{"error": {"details": []}}', NOW).reported


def test_snapshot_keeps_earlier_numbers_and_notes_each_success():
    usage.record_response("c", {"x-ratelimit-remaining-requests": "9"}, 200, now=NOW)
    later = datetime(2026, 12, 31, 10, 5, tzinfo=UTC)
    snap = usage.record_response("c", {}, 200, now=later)
    assert snap.requests == usage.QuotaLimit(None, 9, None)
    assert snap.captured_at == "2026-12-31T10:00:00Z"
    assert snap.last_success_at == "2026-12-31T10:05:00Z"
    assert usage.get_snapshot("other") is None


def _connect(ctx):
    view = create_connection(
        ctx, AIConnectionCreate(label="Test", model="m", base_url="https://api.example/v1")
    )
    return set_credential(ctx, view.id, KEY)


def _ok(headers=None):
    return httpx.Response(
        200,
        headers=headers or {},
        json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "ready"}]}}]},
    )


def test_generate_turn_captures_headers_of_a_success(app_context):
    view = _connect(app_context)
    generate_turn(
        app_context,
        view.id,
        MESSAGES,
        [],
        transport=httpx.MockTransport(
            lambda _r: _ok({"x-codex-primary-used-percent": "10", "x-codex-primary-window-minutes": "300"})
        ),
    )
    snap = usage.get_snapshot(view.id)
    assert snap is not None and snap.kind == "codex" and snap.last_success_at
    assert snap.windows[0].used_percent == 10


def test_generate_turn_captures_a_429_body_and_still_raises(app_context):
    view = _connect(app_context)
    transport = httpx.MockTransport(lambda _r: httpx.Response(429, json=GEMINI_429))
    with pytest.raises(Exception) as caught:
        generate_turn(app_context, view.id, MESSAGES, [], transport=transport)
    assert getattr(caught.value, "code", None) == "PROVIDER_RATE_LIMITED"
    snap = usage.get_snapshot(view.id)
    assert snap is not None and snap.kind == "gemini" and snap.retry_after_s == 34
    assert snap.last_success_at is None


def test_refresh_usage_goes_through_the_runtime_and_swallows_provider_errors(app_context):
    view = _connect(app_context)
    transport = httpx.MockTransport(lambda _r: httpx.Response(429, headers={"retry-after": "12"}))
    runtime.refresh_usage(app_context, view.id, transport=transport)
    snap = usage.get_snapshot(view.id)
    assert snap is not None and snap.retry_after_s == 12


def test_quota_status_endpoint_exposes_the_snapshot_and_the_check_button(
    api_client, app_context, monkeypatch
):
    view = _connect(app_context)
    with app_context.db.transaction() as tx:
        put_workflow_settings(tx, WorkflowSettings(ai_connection_id=view.id))

    empty = api_client.get("/ai-quota-status").json()["usage"]
    assert empty["reported"] is False and empty["windows"] == [] and empty["last_success_at"] is None

    usage.record_response(
        view.id,
        {"x-codex-primary-used-percent": "40", "x-codex-primary-window-minutes": "300",
         "x-codex-primary-reset-after-seconds": "600", "x-ratelimit-remaining-requests": "5"},
        200,
    )
    body = api_client.get("/ai-quota-status").json()["usage"]
    assert body["reported"] is True and body["source"] == "codex"
    assert body["windows"][0]["used_percent"] == 40 and body["windows"][0]["window_minutes"] == 300
    assert body["requests"]["remaining"] == 5 and body["last_success_at"]

    calls = []
    monkeypatch.setattr(runtime, "refresh_usage", lambda _ctx, cid: calls.append(cid))
    assert api_client.post("/ai-quota-status/check").status_code == 200
    assert calls == [view.id]


def test_check_needs_a_workflow_connection(api_client):
    assert api_client.post("/ai-quota-status/check").status_code == 422


def test_refresh_usage_reports_a_failed_check_but_not_a_429(app_context):
    view = _connect(app_context)
    limited = httpx.MockTransport(lambda _r: httpx.Response(429, headers={"retry-after": "5"}))
    assert runtime.refresh_usage(app_context, view.id, transport=limited) is None
    broken = httpx.MockTransport(lambda _r: httpx.Response(500))
    assert runtime.refresh_usage(app_context, view.id, transport=broken) is not None


def test_a_later_success_clears_an_old_retry_time():
    usage.record_response("r", {"retry-after": "30"}, 429, now=NOW)
    snap = usage.record_response("r", {}, 200, now=NOW)
    assert snap.retry_after_s is None and snap.retry_at is None and snap.quota_ids == ()
