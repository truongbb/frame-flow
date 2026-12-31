"""Latest provider quota snapshot per AI connection, read from rate-limit response headers.

Every provider response (success or 429) passes through ``record_response``. Only parsed numbers
are kept (limits, remaining counts, percentages, reset times, quota ids): never a response body,
a header value that was not parsed, a key or a prompt. The snapshot lives in memory: it describes
a short window, so after a restart it is empty until the next request.
"""

from __future__ import annotations

import json
import math
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

# Which header family the numbers came from.
KIND_OPENAI = "openai"
KIND_ANTHROPIC = "anthropic"
KIND_CODEX = "codex"
KIND_GEMINI = "gemini"
KIND_RETRY_AFTER = "retry_after"

_MAX_WAIT_S = 365 * 24 * 3600.0
_MAX_QUOTA_IDS = 6
_MAX_ID_LEN = 120


@dataclass(frozen=True)
class QuotaLimit:
    """One counted limit (requests or tokens) of the current window."""

    limit: float | None = None
    remaining: float | None = None
    resets_at: str | None = None


@dataclass(frozen=True)
class QuotaWindow:
    """A time window with a used share, as Codex reports (primary / secondary)."""

    name: str
    used_percent: float | None = None
    window_minutes: int | None = None
    resets_at: str | None = None


@dataclass(frozen=True)
class UsageSnapshot:
    kind: str | None = None
    captured_at: str | None = None
    last_success_at: str | None = None
    windows: tuple[QuotaWindow, ...] = ()
    requests: QuotaLimit | None = None
    tokens: QuotaLimit | None = None
    retry_after_s: float | None = None
    retry_at: str | None = None
    quota_ids: tuple[str, ...] = field(default_factory=tuple)

    @property
    def reported(self) -> bool:
        """Whether the provider told us anything about its quota."""
        return bool(
            self.windows
            or self.requests
            or self.tokens
            or self.retry_after_s is not None
            or self.quota_ids
        )


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        number = float(value.strip())
    except ValueError:
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _lower(headers: Mapping[str, str]) -> dict[str, str]:
    return {str(k).lower(): str(v) for k, v in headers.items()}


_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
_UNIT_S = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}


def _duration_s(value: str | None) -> float | None:
    """Seconds of an OpenAI reset value: "1s", "6m0s", "120ms", "1h2m3s" or plain seconds."""
    if value is None or not value.strip():
        return None
    text = value.strip().lower()
    plain = _number(text)
    if plain is not None:
        return min(plain, _MAX_WAIT_S)
    parts = _DURATION.findall(text)
    if not parts or "".join(n + u for n, u in parts) != text:
        return None
    return min(sum(float(n) * _UNIT_S[u] for n, u in parts), _MAX_WAIT_S)


def retry_after_s(value: str | None, now: datetime) -> float | None:
    """Seconds a ``Retry-After`` header asks to wait (delta-seconds or an HTTP date)."""
    if value is None or not value.strip():
        return None
    seconds = _number(value)
    if seconds is None:
        try:
            when = parsedate_to_datetime(value.strip())
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = max(0.0, (when - now).total_seconds())
    return min(seconds, _MAX_WAIT_S)


def _rfc3339(value: str | None) -> str | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return _iso(moment)


def _after(now: datetime, seconds: float | None) -> str | None:
    return None if seconds is None else _iso(now + timedelta(seconds=seconds))


def _openai_limit(h: Mapping[str, str], suffix: str, now: datetime) -> QuotaLimit | None:
    limit = _number(h.get(f"x-ratelimit-limit-{suffix}"))
    remaining = _number(h.get(f"x-ratelimit-remaining-{suffix}"))
    reset = _duration_s(h.get(f"x-ratelimit-reset-{suffix}"))
    if limit is None and remaining is None:
        return None
    return QuotaLimit(limit, remaining, _after(now, reset))


def _anthropic_limit(h: Mapping[str, str], name: str) -> QuotaLimit | None:
    limit = _number(h.get(f"anthropic-ratelimit-{name}-limit"))
    remaining = _number(h.get(f"anthropic-ratelimit-{name}-remaining"))
    if limit is None and remaining is None:
        return None
    return QuotaLimit(limit, remaining, _rfc3339(h.get(f"anthropic-ratelimit-{name}-reset")))


def _codex_window(h: Mapping[str, str], which: str, now: datetime) -> QuotaWindow | None:
    used = _number(h.get(f"x-codex-{which}-used-percent"))
    minutes = _number(h.get(f"x-codex-{which}-window-minutes"))
    after = _number(h.get(f"x-codex-{which}-reset-after-seconds"))
    at = _number(h.get(f"x-codex-{which}-reset-at"))
    if used is None and minutes is None and after is None and at is None:
        return None
    resets = _after(now, after)
    if resets is None and at is not None and at < 4e9:
        resets = _iso(datetime.fromtimestamp(at, UTC))
    return QuotaWindow(
        which, None if used is None else min(used, 100.0), None if minutes is None else int(minutes), resets
    )


def parse_rate_headers(headers: Mapping[str, str], now: datetime | None = None) -> UsageSnapshot:
    """The quota facts of a response's headers; an empty snapshot when it carries none."""
    now = now or datetime.now(UTC)
    h = _lower(headers)
    windows = tuple(
        w for w in (_codex_window(h, "primary", now), _codex_window(h, "secondary", now)) if w
    )
    requests = _openai_limit(h, "requests", now)
    tokens = _openai_limit(h, "tokens", now)
    kind = KIND_OPENAI if (requests or tokens) else None
    anth_requests = _anthropic_limit(h, "requests")
    anth_tokens = _anthropic_limit(h, "tokens") or _anthropic_limit(h, "input-tokens")
    if anth_requests or anth_tokens:
        requests, tokens, kind = anth_requests, anth_tokens, KIND_ANTHROPIC
    if windows:
        kind = KIND_CODEX
    wait = retry_after_s(h.get("retry-after"), now)
    if kind is None and wait is not None:
        kind = KIND_RETRY_AFTER
    return UsageSnapshot(
        kind=kind,
        windows=windows,
        requests=requests,
        tokens=tokens,
        retry_after_s=wait,
        retry_at=_after(now, wait),
    )


def parse_gemini_quota_body(text: str, now: datetime | None = None) -> UsageSnapshot:
    """RetryInfo.retryDelay and QuotaFailure ids of a Google 429 body; only those numbers and ids."""
    now = now or datetime.now(UTC)
    try:
        data: Any = json.loads(text)
    except (ValueError, RecursionError):
        return UsageSnapshot()
    error = data.get("error") if isinstance(data, dict) else None
    details = error.get("details") if isinstance(error, dict) else None
    if not isinstance(details, list):
        return UsageSnapshot()
    wait: float | None = None
    ids: list[str] = []
    for item in details:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("@type", ""))
        if kind.endswith("RetryInfo"):
            delay = item.get("retryDelay")
            if isinstance(delay, str):
                wait = _duration_s(delay)
        elif kind.endswith("QuotaFailure") and isinstance(item.get("violations"), list):
            for violation in item["violations"]:
                if not isinstance(violation, dict):
                    continue
                for name in ("quotaId", "quotaMetric"):
                    value = violation.get(name)
                    if isinstance(value, str) and value and len(ids) < _MAX_QUOTA_IDS:
                        entry = value[:_MAX_ID_LEN]
                        if entry not in ids:
                            ids.append(entry)
                        break
    if wait is None and not ids:
        return UsageSnapshot()
    return UsageSnapshot(
        kind=KIND_GEMINI, retry_after_s=wait, retry_at=_after(now, wait), quota_ids=tuple(ids)
    )


_snapshots: dict[str, UsageSnapshot] = {}
_lock = threading.Lock()


def record_response(
    connection_id: str,
    headers: Mapping[str, str],
    status: int,
    body_text: str | None = None,
    now: datetime | None = None,
) -> UsageSnapshot:
    """Fold one provider response into the connection's snapshot and return it."""
    now = now or datetime.now(UTC)
    fresh = parse_rate_headers(headers, now)
    if status == 429 and body_text and not fresh.reported:
        fresh = parse_gemini_quota_body(body_text, now)
    stamp = _iso(now)
    with _lock:
        previous = _snapshots.get(connection_id, UsageSnapshot())
        last_ok = stamp if 200 <= status < 300 else previous.last_success_at
        if fresh.reported:
            snapshot = replace(fresh, captured_at=stamp, last_success_at=last_ok)
        elif 200 <= status < 300:
            # A success without headers: the earlier numbers may still hold, but an old
            # "retry at" from a 429 no longer does.
            snapshot = replace(
                previous, last_success_at=last_ok, retry_after_s=None, retry_at=None, quota_ids=()
            )
        else:
            snapshot = replace(previous, last_success_at=last_ok)
        _snapshots[connection_id] = snapshot
        return snapshot


def get_snapshot(connection_id: str) -> UsageSnapshot | None:
    with _lock:
        return _snapshots.get(connection_id)


def reset_snapshots() -> None:
    with _lock:
        _snapshots.clear()
