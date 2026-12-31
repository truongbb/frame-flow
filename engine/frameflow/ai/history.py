"""Request-time views of a long AI conversation that still fit the model's context window.

Every request resends the whole conversation, and state snapshots (the source context, the
quality report, the voice candidates) are fetched again and again during a long run. Their old
copies are stale but still count against the context window: two runs failed with HTTP 400 once
the text alone passed 1.8 MB. The durable checkpoint history is never changed here: each request
is built from a compacted copy, the way ``select_batch`` leaves media out.

Only message contents change. No message is dropped or reordered, so every tool call keeps its
matching tool result and each protocol's pairing rules still hold.
"""

from __future__ import annotations

import json
from typing import Any

from frameflow.errors import ErrorCode, FrameFlowError

NONE = 0
SUPERSEDED = 1
AGGRESSIVE = 2
LEVEL_NAMES = {NONE: "none", SUPERSEDED: "superseded", AGGRESSIVE: "aggressive"}

# Below this much text a request is sent exactly as saved: short runs keep a stable prompt
# prefix (provider caching) and their full history. Above it stale snapshots are left out.
COMPACT_ABOVE_BYTES = 300_000
# An unexplained HTTP 400 for a request smaller than this is not about its size.
RETRY_ABOVE_BYTES = 200_000
# A compacted retry is only worth it when it removes at least this share of the text.
_MIN_RETRY_SAVING = 0.1

SOURCE_CONTEXT_MARK = "CURRENT SOURCE CONTEXT:\n"
_GOAL_PREFIX = '{"goal"'

# Tools whose result is a complete read-only snapshot of one state: a newer result makes the
# older ones stale. Each only reads (see tools.dispatch_tool and retry.REPLAY_SAFE_TOOLS).
_SNAPSHOT_TOOLS = {
    "get_source_context": "source",
    "get_quality_report": "quality_report",
    "analyze_audio": "candidates",
    "list_voice_references": "voice_references",
}
# Large fields inside other results that repeat a snapshot. Only the field is left out: the
# rest of the result (status, job and artifact IDs, revisions) stays.
_SNAPSHOT_FIELDS: dict[str, dict[str, str]] = {
    "synthesize_utterances": {"candidates": "candidates"},
    "save_speech_plan": {"utterances": "speech_plan"},
}
# The parts of a source context that are snapshots of their own.
_SOURCE_PARTS = {"candidates": "candidates", "speech_plan": "speech_plan"}
# Small results are kept whatever they say: leaving them out saves nothing.
_SMALL_CHARS = 1_000
# Level 1 caps: one result larger than this is cut, even the newest snapshot (with a higher cap).
MAX_RESULT_CHARS = 128_000
MAX_SNAPSHOT_CHARS = 600_000
# Level 2: the last few model turns stay whole; older large results and call arguments shrink.
KEEP_RECENT_TURNS = 4
_OLD_RESULT_CHARS = 2_000
_OLD_USER_CHARS = 4_000
_OLD_ARGUMENT_CHARS = 2_000
_HEAD_CHARS = 600


def text_bytes(messages: list[dict[str, Any]]) -> int:
    """Encoded size of a request without its inline media (counted separately)."""
    total = 0
    for message in messages:
        size = len(json.dumps(message, ensure_ascii=False, default=str).encode("utf-8"))
        content = message.get("content")
        if isinstance(content, list):
            for block in content:
                data = block.get("data_base64") if isinstance(block, dict) else None
                if isinstance(data, str):
                    size -= len(data)
        total += max(0, size)
    return total


def level_for(size: int) -> int:
    """The compaction a request of ``size`` text bytes gets before it is first sent."""
    return SUPERSEDED if size > COMPACT_ABOVE_BYTES else NONE


def should_retry_compacted(error: FrameFlowError, size: int) -> bool:
    """True when a rejected request may have been too large for the model's context window.

    The provider body is often empty, so an unexplained 400 counts when the request was large.
    A body that names an invalid setting (model, key, argument) is never retried.
    """
    details = error.details or {}
    if error.code != ErrorCode.PROVIDER_REQUEST_FAILED:
        return False
    if details.get("http_status") not in (400, 413):
        return False
    rejection = details.get("rejection")
    if rejection == "too_large":
        return True
    if rejection == "invalid":
        return False
    return size >= RETRY_ABOVE_BYTES


def worth_retrying(before: int, after: int) -> bool:
    return after <= before * (1 - _MIN_RETRY_SAVING)


def _parse(content: str) -> dict[str, Any] | None:
    try:
        value = json.loads(content)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _usable(value: dict[str, Any] | None) -> bool:
    return value is not None and value.get("status") in (None, "ok")


def _superseded(name: str) -> str:
    return json.dumps(
        {"status": "ok", "note": f"[superseded by a later {name} result; use the latest one]"}
    )


def _field_note(kind: str) -> str:
    return f"[superseded by a later {kind} snapshot; use the latest one]"


def _cut(text: str, limit: int, head: int | None = None) -> str:
    if len(text) <= limit:
        return text
    kept = text[: head if head is not None else limit]
    return (
        f"{kept}\n[... truncated: {len(text)} characters in full; the rest was left out of "
        "this request to fit the model's context window]"
    )


def _supersede(out: list[dict[str, Any]]) -> set[int]:
    """Replace stale snapshot copies in ``out``; the indices that hold the newest ones."""
    seen: set[str] = set()
    latest: set[int] = set()
    for index in range(len(out) - 1, -1, -1):
        message = out[index]
        role, content = message.get("role"), message.get("content")
        if not isinstance(content, str):
            continue
        if role == "tool":
            name = str(message.get("name") or "")
            kind = _SNAPSHOT_TOOLS.get(name)
            fields = _SNAPSHOT_FIELDS.get(name)
            if kind is None and fields is None:
                continue
            value = _parse(content)
            if value is None or not _usable(value):
                continue
            if kind is not None:
                if kind in seen:
                    if len(content) > _SMALL_CHARS:
                        out[index] = {**message, "content": _superseded(name)}
                    continue
                seen.add(kind)
                latest.add(index)
                if kind == "source":
                    seen.update(part for key, part in _SOURCE_PARTS.items() if key in value)
                continue
            changed = False
            for field, part in (fields or {}).items():
                if field not in value:
                    continue
                if part in seen:
                    value[field] = _field_note(part)
                    changed = True
                else:
                    seen.add(part)
            if changed:
                out[index] = {**message, "content": json.dumps(value, ensure_ascii=False)}
        elif role == "user" and SOURCE_CONTEXT_MARK in content:
            head, _, body = content.partition(SOURCE_CONTEXT_MARK)
            if "source" in seen:
                out[index] = {
                    **message,
                    "content": head + SOURCE_CONTEXT_MARK + _field_note("source context"),
                }
                continue
            seen.add("source")
            latest.add(index)
            parsed = _parse(body)
            if parsed is not None:
                seen.update(part for key, part in _SOURCE_PARTS.items() if key in parsed)
        elif role == "user" and content.startswith(_GOAL_PREFIX):
            # The first user message: the goal, the source context at the start and the limits.
            value = _parse(content)
            if value is None or not isinstance(value.get("source"), dict):
                continue
            if "source" in seen:
                value["source"] = _field_note("source context")
                out[index] = {**message, "content": json.dumps(value, ensure_ascii=False)}
                continue
            seen.add("source")
            latest.add(index)
            seen.update(part for key, part in _SOURCE_PARTS.items() if key in value["source"])
    return latest


def _cap(out: list[dict[str, Any]], latest: set[int]) -> None:
    for index, message in enumerate(out):
        content = message.get("content")
        if message.get("role") != "tool" or not isinstance(content, str):
            continue
        limit = MAX_SNAPSHOT_CHARS if index in latest else MAX_RESULT_CHARS
        if len(content) > limit:
            out[index] = {**message, "content": _cut(content, limit)}


def _compact_arguments(arguments: object) -> object:
    text = json.dumps(arguments, ensure_ascii=False, default=str)
    if len(text) <= _OLD_ARGUMENT_CHARS:
        return arguments
    return {
        "_compacted": f"Arguments ({len(text)} characters) left out of older history to fit "
        "the context window. The tool result follows."
    }


def _compact_assistant(message: dict[str, Any], *, arguments: bool) -> dict[str, Any]:
    """An older model turn without opaque thought signatures and, with ``arguments``, without
    large call arguments.

    Gemini validates thought signatures only in the current turn (after the last user text);
    older ones may be left out. Calls keep their IDs and names, so results still pair.
    """
    result = dict(message)
    if arguments and isinstance(message.get("tool_calls"), list):
        result["tool_calls"] = [
            {**call, "arguments": _compact_arguments(call.get("arguments"))}
            if isinstance(call, dict) else call
            for call in message["tool_calls"]
        ]
    if isinstance(message.get("provider_tool_calls"), list):
        calls = []
        for call in message["provider_tool_calls"]:
            if not isinstance(call, dict):
                calls.append(call)
                continue
            call = {key: value for key, value in call.items() if key != "extra_content"}
            function = call.get("function")
            if isinstance(function, dict) and isinstance(function.get("arguments"), str):
                text = function["arguments"]
                parsed = _parse(text)
                if arguments and len(text) > _OLD_ARGUMENT_CHARS:
                    compacted = _compact_arguments(text if parsed is None else parsed)
                    call["function"] = {**function, "arguments": json.dumps(compacted)}
                elif parsed is not None:
                    # Models often send pretty-printed JSON: the same arguments, minified.
                    call["function"] = {
                        **function, "arguments": json.dumps(parsed, ensure_ascii=False)
                    }
            calls.append(call)
        result["provider_tool_calls"] = calls
    if isinstance(message.get("provider_parts"), list):
        parts = []
        for part in message["provider_parts"]:
            if not isinstance(part, dict):
                parts.append(part)
                continue
            part = {key: value for key, value in part.items() if key != "thoughtSignature"}
            call = part.get("functionCall")
            if arguments and isinstance(call, dict) and "args" in call:
                part["functionCall"] = {**call, "args": _compact_arguments(call["args"])}
            parts.append(part)
        result["provider_parts"] = parts
    return result


def _aggressive(out: list[dict[str, Any]], latest: set[int]) -> None:
    turns = [
        index for index, message in enumerate(out)
        if message.get("role") == "assistant" and not message.get("evidence_batch_summary")
    ]
    recent = turns[-KEEP_RECENT_TURNS] if len(turns) >= KEEP_RECENT_TURNS else 0
    user_texts = [
        index for index, message in enumerate(out)
        if message.get("role") == "user" and isinstance(message.get("content"), str)
    ]
    # The current turn (after the last user text) keeps its signatures and their arguments.
    current = user_texts[-1] + 1 if user_texts else 0
    first_user = user_texts[0] if user_texts else -1
    for index, message in enumerate(out):
        role, content = message.get("role"), message.get("content")
        if role == "assistant":
            if index < current and not message.get("evidence_batch_summary"):
                out[index] = _compact_assistant(message, arguments=index < recent)
            continue
        if index >= recent or index in latest or not isinstance(content, str):
            continue
        if role == "tool" and len(content) > _OLD_RESULT_CHARS:
            out[index] = {**message, "content": _cut(content, _OLD_RESULT_CHARS, _HEAD_CHARS)}
        elif role == "user" and index != first_user and len(content) > _OLD_USER_CHARS:
            out[index] = {**message, "content": _cut(content, _OLD_USER_CHARS, _HEAD_CHARS)}


def compact(messages: list[dict[str, Any]], level: int) -> list[dict[str, Any]]:
    """A request view of ``messages`` at ``level``; ``messages`` and its dicts stay unchanged.

    ``SUPERSEDED``: stale copies of snapshots become short notes and any single huge result is
    cut. ``AGGRESSIVE`` also shortens large results, user notes and call arguments older than
    the last few model turns, and drops old thought signatures. The system prompt, the goal,
    the newest snapshots, evidence observations and every message's role and IDs are kept.
    """
    out = list(messages)
    if level <= NONE:
        return out
    latest = _supersede(out)
    _cap(out, latest)
    if level >= AGGRESSIVE:
        _aggressive(out, latest)
    return out
