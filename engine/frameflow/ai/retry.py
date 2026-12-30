"""Automatic retry schedule of AI model requests and how a waiting run is shown."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

# Transient provider failures a run retries by itself before it waits for the user. Delays are
# seconds between tries; every retry is a request the provider did not process.
UNREACHABLE = "PROVIDER_UNREACHABLE"
RATE_LIMITED = "PROVIDER_RATE_LIMITED"
GATEWAY = "PROVIDER_GATEWAY_UNAVAILABLE"
DELAYS: dict[str, tuple[int, ...]] = {
    UNREACHABLE: (5, 15, 45, 120, 300),
    RATE_LIMITED: (30, 60, 120, 300),
    GATEWAY: (10, 30, 90),
}
# The longest a run ever waits for one retry (a larger Retry-After is cut to it). A retry time
# further away than this means the clock moved backwards, so the run is due.
MAX_WAIT_S = 600.0


def view_fields(auto_retry: Any, state: str) -> dict[str, Any]:
    """Structured retry data for the UI of a run that is queued for an automatic retry."""
    if isinstance(auto_retry, str):
        try:
            auto_retry = json.loads(auto_retry)
        except ValueError:
            return {}
    if state != "queued" or not isinstance(auto_retry, dict):
        return {}
    next_at, attempt, limit = (
        auto_retry.get("next_at"),
        auto_retry.get("attempt"),
        auto_retry.get("limit"),
    )
    if not isinstance(next_at, int | float) or type(attempt) is not int or type(limit) is not int:
        return {}
    when = datetime.fromtimestamp(next_at, UTC).isoformat(timespec="seconds")
    return {
        "retry_next_at": when.replace("+00:00", "Z"),
        "retry_attempt": attempt,
        "retry_limit": limit,
        "retry_code": str(auto_retry.get("code") or ""),
    }
