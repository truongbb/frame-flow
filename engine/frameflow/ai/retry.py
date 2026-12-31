"""Automatic retry schedule of AI model requests and how a waiting run is shown."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

# One failing operation is retried at most this many times, whatever mix of failures it meets,
# before the run waits for the user. A step that succeeds starts a fresh budget.
MAX_RETRIES = 5
# Why a run retries. Delays are seconds before each of the tries.
UNREACHABLE = "PROVIDER_UNREACHABLE"
RATE_LIMITED = "PROVIDER_RATE_LIMITED"
GATEWAY = "PROVIDER_GATEWAY_UNAVAILABLE"
# The provider answered with something unusable: processed, so the turn stays counted.
INVALID_RESPONSE = "MODEL_INVALID_RESPONSE"
# The connection was lost or the server failed after the request was sent. It may have been
# billed, so the turn stays counted. The user accepts a possible duplicate charge.
OUTCOME_UNKNOWN = "MODEL_OUTCOME_UNKNOWN"
# The app (not the provider) stopped a step: shutdown, crash, expired lease, busy database or an
# unexpected error. The first try is immediate; later ones wait, so a crash cannot loop fast.
INTERRUPTED = "RUN_INTERRUPTED"
DELAYS: dict[str, tuple[int, int, int, int, int]] = {
    UNREACHABLE: (5, 15, 45, 120, 300),
    RATE_LIMITED: (30, 60, 120, 300, 600),
    GATEWAY: (10, 30, 90, 180, 300),
    INVALID_RESPONSE: (5, 15, 45, 90, 180),
    OUTCOME_UNKNOWN: (5, 15, 45, 90, 180),
    INTERRUPTED: (0, 5, 15, 45, 90),
}
# The longest a run ever waits for one retry (a larger Retry-After is cut to it). A retry time
# further away than this means the clock moved backwards, so the run is due.
MAX_WAIT_S = 600.0

# Tools an interrupted run may call again without a receipt. Every entry is one of:
# - read-only (evidence rows of a lost call are simply never shown to the model);
# - keyed by command_id, with the receipt saved in the same transaction as the change, so a
#   missing receipt proves nothing was changed (cue edits, speech plan, child jobs);
# - one transaction that writes the same value again under the run's lease and revision pin.
# A new tool stays out, and pauses the run when interrupted, until it is checked against this.
REPLAY_SAFE_TOOLS = frozenset(
    {
        # read-only
        "get_source_context",
        "get_frames",
        "get_audio_excerpt",
        "inspect_preview",
        "analyze_audio",
        "get_quality_report",
        "list_voice_references",
        "request_review",
        "finish_run",
        # receipt by command_id
        "apply_segment_changes",
        "save_speech_plan",
        "update_speech_utterances",
        "run_extraction",
        "run_separation",
        "synthesize_utterances",
        "render_preview",
        # Each report row's id derives from command_id and candidate (INSERT OR IGNORE), and a
        # replay skips candidates that already have it; re-cut evidence rows are never shown.
        "review_audio_candidates",
        # same value again
        "update_render_spec",
        "patch_render_spec",  # merging the same patch again gives the same value
        "select_voice_reference",
    }
)

_PAUSED = frozenset({"waiting_auth", "waiting_quota", "waiting_review", "failed"})


def used(checkpoint: dict[str, Any]) -> int:
    """Automatic retries already made for the operation the run is on."""
    attempts = (checkpoint.get("auto_retry") or {}).get("attempts") or {}
    return sum(int(count) for count in attempts.values())


def schedule(
    checkpoint: dict[str, Any],
    kind: str,
    now: float,
    *,
    retry_after_s: object = None,
    immediate: bool = False,
) -> float | None:
    """Save the next automatic retry in ``checkpoint``; its delay, or None when none is left."""
    count = used(checkpoint)
    if count >= MAX_RETRIES:
        return None
    delay = 0.0 if immediate else float(DELAYS[kind][count])
    if kind == RATE_LIMITED and isinstance(retry_after_s, int | float) and retry_after_s >= 0:
        delay = min(max(float(retry_after_s), 1.0), MAX_WAIT_S)
    attempts = dict((checkpoint.get("auto_retry") or {}).get("attempts") or {})
    attempts[kind] = int(attempts.get(kind, 0)) + 1
    checkpoint["auto_retry"] = {
        "code": kind,
        "attempt": count + 1,
        "limit": MAX_RETRIES,
        "next_at": now + delay,
        "attempts": attempts,
    }
    return delay


def clear(checkpoint: dict[str, Any]) -> None:
    """The step succeeded or the user resumed: the next failure gets a fresh budget."""
    checkpoint.pop("auto_retry", None)
    checkpoint.pop("auto_retries_used", None)
    checkpoint.pop("auto_mode_quota_until", None)


def give_up(checkpoint: dict[str, Any]) -> bool:
    """The run stops here: keep only how many retries were made. True when that changed it."""
    count = used(checkpoint)
    if checkpoint.pop("auto_retry", None) is None:
        return False
    if count:
        checkpoint["auto_retries_used"] = count
    return True


def retries_used(value: Any, state: str) -> int | None:
    """The API's ``auto_retries_used``: only a run that stopped after retrying has one."""
    return value if state in _PAUSED and type(value) is int and value > 0 else None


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
