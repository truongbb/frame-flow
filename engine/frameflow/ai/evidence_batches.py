"""Bound inline media per model request without dropping unreviewed evidence."""

from __future__ import annotations

import json
import queue
import re
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from frameflow.errors import ErrorCode, FrameFlowError, ValidationFailed

MAX_BATCH_MEDIA_BYTES = 1_500_000
# A run that needs several requests for its media splits it into chunks of about this size and
# reviews up to MAX_PARALLEL_EVIDENCE_REQUESTS of them at once: a provider answers a small chunk
# much faster than a big one, and the chunks do not depend on each other.
PARALLEL_BATCH_MEDIA_BYTES = 600_000
# The runtime's per-connection request limit bounds the total load, so a run may use more.
MAX_PARALLEL_EVIDENCE_REQUESTS = 5
# A chunk request carries the run's goal and the results that produced its media, cut to this.
MAX_LEAD_CHARS = 6_000
MAX_RESULT_CHARS = 8_000
_EVIDENCE_TEXT = re.compile(r"Evidence for tool \S+ \(([^()\s]+)\)\.")
BATCH_INSTRUCTION = (
    "Review only the media attached to this evidence batch. More requested media is still "
    "pending and will be sent in later batches. Reply with concise observations (at most "
    "400 words), preserving tool/evidence IDs, timestamps, transcribed words, and uncertainty. "
    "Do not call tools, edit content, finish the workflow, or mark a quality review as passed "
    "yet. Do not claim to have seen or heard pending media. These observations will be saved "
    "as text before the next batch; the raw media will not be sent again after success."
)
PARALLEL_BATCH_INSTRUCTION = (
    "Review only the media attached to this evidence chunk ({index} of {total}). The other "
    "requested media is reviewed in separate requests running in parallel, and you cannot see "
    "it. Reply with concise observations (at most 400 words), preserving tool/evidence IDs, "
    "timestamps, transcribed words, media block indices, and uncertainty. Do not call tools, "
    "edit content, finish the workflow, or mark a quality review as passed. Do not claim to "
    "have seen or heard media outside this chunk. Your observations are saved as text and "
    "combined with the other chunks afterwards; the raw media will not be sent again after "
    "success."
)

MediaKey = tuple[int, int]
_OVERSIZED = (
    "A media sample exceeds the 1.5 MB request budget. Request a shorter audio "
    "excerpt or a smaller image before continuing. Pending evidence is kept."
)


def _media_blocks(messages: list[dict[str, Any]]) -> list[tuple[int, int, dict[str, Any]]]:
    return [
        (mi, bi, block)
        for mi, message in enumerate(messages)
        if isinstance(message.get("content"), list)
        for bi, block in enumerate(message["content"])
        if block.get("type") != "text"
    ]


def _labelled(
    mi: int, message: dict[str, Any], selected: set[MediaKey],
) -> tuple[dict[str, Any], bool]:
    """A list-content message with only the selected media blocks, labelled by position.

    The flag tells whether any selected media remains in it.
    """
    content = []
    indices = []
    for bi, block in enumerate(message["content"]):
        if block.get("type") == "text":
            content.append(block)
        elif (mi, bi) in selected:
            indices.append(str(bi + 1))
            content.append(block)
    if indices:
        label = "Attached media correspond to original content blocks " + ", ".join(indices)
        label += " of this tool result, in order. Keep these indices in observations."
        if content and content[0].get("type") == "text":
            content[0] = {**content[0], "text": content[0].get("text", "") + " " + label}
        else:
            content.insert(0, {"type": "text", "text": label})
    return {**message, "content": content or [
        {"type": "text", "text": "[Media pending in a later evidence batch]"}
    ]}, bool(indices)


def _request_with(
    messages: list[dict[str, Any]], selected: set[MediaKey],
) -> list[dict[str, Any]]:
    """The conversation with only the selected media blocks, each message labelled."""
    batch = []
    for mi, message in enumerate(messages):
        if not isinstance(message.get("content"), list):
            batch.append(message)
        else:
            batch.append(_labelled(mi, message, selected)[0])
    return batch


def select_batch(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], set[MediaKey], bool]:
    """Select a prefix of media blocks; the durable history remains untouched."""
    media = _media_blocks(messages)
    selected: set[MediaKey] = set()
    size = 0
    for mi, bi, block in media:
        length = len(block.get("data_base64", ""))
        if length > MAX_BATCH_MEDIA_BYTES:
            raise ValidationFailed(_OVERSIZED)
        if size + length > MAX_BATCH_MEDIA_BYTES:
            break
        selected.add((mi, bi))
        size += length
    remaining = len(selected) < len(media)
    if not media:
        return list(messages), selected, False

    batch = _request_with(messages, selected)
    if remaining:
        batch.append({"role": "user", "content": BATCH_INSTRUCTION})
    return batch, selected, remaining


def plan_parallel_batches(messages: list[dict[str, Any]]) -> list[set[MediaKey]]:
    """All pending media in order, split into chunks of at most PARALLEL_BATCH_MEDIA_BYTES.

    A single block larger than that gets a chunk of its own (up to the request budget).
    """
    chunks: list[set[MediaKey]] = []
    current: set[MediaKey] = set()
    size = 0
    for mi, bi, block in _media_blocks(messages):
        length = len(block.get("data_base64", ""))
        if length > MAX_BATCH_MEDIA_BYTES:
            raise ValidationFailed(_OVERSIZED)
        if current and size + length > PARALLEL_BATCH_MEDIA_BYTES:
            chunks.append(current)
            current, size = set(), 0
        current.add((mi, bi))
        size += length
    if current:
        chunks.append(current)
    return chunks


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n[... truncated for this evidence chunk]"


def _lead_message(message: dict[str, Any]) -> dict[str, Any] | None:
    """The run's first user message cut down to the goal; None when nothing is left."""
    content = message.get("content")
    if isinstance(content, list):
        text = [block for block in content if block.get("type") == "text"]
        return {**message, "content": text} if text else None
    if not isinstance(content, str):
        return None
    try:
        value = json.loads(content)
    except ValueError:
        value = None
    if isinstance(value, dict) and "goal" in value:
        # The source context is a large snapshot the final request carries anyway.
        content = json.dumps(
            {key: value[key] for key in ("goal", "limits") if key in value}, ensure_ascii=False
        )
    return {**message, "content": _cut(content, MAX_LEAD_CHARS)}


def _producer(messages: list[dict[str, Any]], mi: int) -> int | None:
    """Index of the assistant message whose tool call produced the media message ``mi``."""
    content = messages[mi].get("content")
    if not isinstance(content, list) or not content or content[0].get("type") != "text":
        return None
    match = _EVIDENCE_TEXT.match(str(content[0].get("text", "")))
    if match is None:
        return None
    for ai in range(mi - 1, -1, -1):
        message = messages[ai]
        if message.get("role") == "assistant" and any(
            isinstance(call, dict) and call.get("id") == match.group(1)
            for call in message.get("tool_calls") or []
        ):
            return ai
    return None


def _lean_context(messages: list[dict[str, Any]], selected: set[MediaKey]) -> list[dict[str, Any]]:
    """Only what an observer of this chunk's media needs, in the original order."""
    media_at = sorted({mi for mi, _ in selected})
    keep: dict[int, dict[str, Any]] = {}
    for mi, message in enumerate(messages):
        if message.get("role") == "system":
            keep[mi] = message
    first_user = next((mi for mi, m in enumerate(messages) if m.get("role") == "user"), None)
    if first_user is not None and first_user not in media_at:
        lead = _lead_message(messages[first_user])
        if lead is not None:
            keep[first_user] = lead
    for mi in media_at:
        producer = _producer(messages, mi)
        if producer is not None and producer not in keep:
            keep[producer] = messages[producer]
            ids = {call.get("id") for call in messages[producer].get("tool_calls") or []}
            for ti in range(producer + 1, mi):
                result = messages[ti]
                if result.get("role") != "tool":
                    break
                if result.get("tool_call_id") in ids:
                    content = result.get("content")
                    keep[ti] = (
                        {**result, "content": _cut(content, MAX_RESULT_CHARS)}
                        if isinstance(content, str) else result
                    )
        keep[mi] = _labelled(mi, messages[mi], selected)[0]
    return [keep[mi] for mi in sorted(keep)]


def parallel_batch_request(
    messages: list[dict[str, Any]], selected: set[MediaKey], index: int, total: int,
) -> list[dict[str, Any]]:
    """An observation-only request for one chunk, without the rest of the history.

    It carries the system prompt, the run's goal (trimmed), what produced this chunk's media
    (the assistant's tool call and its results, so IDs, timestamps and expected text are known),
    the chunk's media and the instruction. Resending the whole history to every chunk would
    multiply the input tokens by the number of chunks.
    """
    batch = _lean_context(messages, selected)
    batch.append({
        "role": "user",
        "content": PARALLEL_BATCH_INSTRUCTION.format(index=index, total=total),
    })
    return batch


def consume_batch(
    messages: list[dict[str, Any]], selected: set[MediaKey],
) -> None:
    """Discard only media whose model response was successfully received."""
    for mi, message in enumerate(messages):
        content = message.get("content")
        if isinstance(content, list):
            message["content"] = [
                {"type": "text", "text": f"[Previously submitted media content block {bi + 1}]"}
                if (mi, bi) in selected else block
                for bi, block in enumerate(content)
            ]


# Extra requests one round may spend to find media a provider rejects (see send_splitting).
MAX_SPLIT_REQUESTS = 8
_PLACEHOLDER_PREFIX = "[media rejected by the AI provider: "


def media_rejected(error: BaseException) -> bool:
    """An HTTP 400 that is not about size: the provider may refuse one of the media items."""
    if not isinstance(error, FrameFlowError) or error.code != ErrorCode.PROVIDER_REQUEST_FAILED:
        return False
    details = error.details or {}
    return details.get("http_status") == 400 and details.get("rejection") != "too_large"


class SplitBudget:
    """How many extra requests a round may still send while isolating rejected media."""

    def __init__(self, limit: int = MAX_SPLIT_REQUESTS) -> None:
        self._lock = threading.Lock()
        self.remaining = limit
        self.used = 0

    def take(self) -> bool:
        with self._lock:
            if self.remaining <= 0:
                return False
            self.remaining -= 1
            self.used += 1
            return True


@dataclass
class SplitOutcome:
    """What sending a group of media items (splitting it on rejection) achieved."""

    answered: list[tuple[list[Any], Any]] = field(default_factory=list)
    rejected: list[Any] = field(default_factory=list)
    failed: list[tuple[list[Any], Exception]] = field(default_factory=list)
    rejection: Exception | None = None  # the provider error behind ``rejected``


def send_splitting(
    items: Sequence[Any], send: Callable[[list[Any]], Any], budget: SplitBudget,
) -> SplitOutcome:
    """Send ``items`` in one request; on a media rejection, retry halves down to single items.

    A group the provider answers is kept with its answer, a single item it rejects is reported
    as rejected, and a group that failed otherwise (or for which the budget ran out) keeps the
    error. Only media rejections are split: any other failure is the caller's to classify. With
    one bad item among n this costs about 2*log2(n) extra requests, never more than ``budget``.
    """
    outcome = SplitOutcome()

    def visit(group: list[Any]) -> None:
        try:
            outcome.answered.append((group, send(group)))
            return
        except Exception as error:  # noqa: BLE001 - classified below or handed back
            failure = error
        if not media_rejected(failure):
            outcome.failed.append((group, failure))
            return
        if len(group) == 1:
            outcome.rejected.append(group[0])
            outcome.rejection = failure
            return
        middle = len(group) // 2
        for half in (group[:middle], group[middle:]):
            if budget.take():
                visit(half)
            else:
                outcome.failed.append((half, failure))

    if items:
        visit(list(items))
    return outcome


def _evidence_label(messages: list[dict[str, Any]], key: MediaKey) -> tuple[str, str | None]:
    """("<tool> evidence <id>", evidence ID) for a media block, from the tool result behind it."""
    mi, bi = key
    content = messages[mi].get("content")
    first = content[0].get("text", "") if isinstance(content, list) and content else ""
    match = re.match(r"Evidence for tool (\S+) \(([^()\s]+)\)\.", str(first))
    if match is None:
        return f"media block {bi + 1}", None
    tool, call_id = match.groups()
    for message in messages:
        if message.get("role") != "tool" or message.get("tool_call_id") != call_id:
            continue
        try:
            result = json.loads(message.get("content") or "")
        except (TypeError, ValueError):
            break
        if not isinstance(result, dict):
            break
        ids = [f.get("evidence_id") for f in result.get("frames") or [] if isinstance(f, dict)]
        ids += [result[k] for k in ("audio_evidence_id", "evidence_id") if result.get(k)]
        # Block 0 is this caption; media keep their positions when consumed or replaced.
        media_index = bi - 1
        if 0 <= media_index < len(ids) and ids[media_index]:
            return f"{tool} evidence {ids[media_index]}", str(ids[media_index])
        break
    return f"{tool} ({call_id}) media block {bi + 1}", None


def reject_media(
    messages: list[dict[str, Any]], keys: set[MediaKey]
) -> list[tuple[str, str | None]]:
    """Replace media the provider rejected with a labelled text placeholder.

    Returns (label, evidence ID) per block, in order: that evidence was never seen by the model.
    """
    refs = {key: _evidence_label(messages, key) for key in keys}
    for mi, message in enumerate(messages):
        content = message.get("content")
        if isinstance(content, list) and any((mi, bi) in keys for bi in range(len(content))):
            message["content"] = [
                {"type": "text", "text": f"{_PLACEHOLDER_PREFIX}{refs[(mi, bi)][0]}; not reviewed]"}
                if (mi, bi) in keys else block
                for bi, block in enumerate(content)
            ]
    return [refs[key] for key in sorted(keys)]


_WITHHELD = {
    "audio": "[Audio not sent: this AI connection cannot hear audio. Call get_audio_excerpt "
    "again to receive it as a local transcript, or use review_audio_candidates; do not claim "
    "to have heard this clip]",
    "image": "[Image not sent: this AI connection cannot see images; do not claim to have "
    "seen it]",
}


def withhold_media(messages: list[dict[str, Any]], kinds: set[str]) -> int:
    """Replace saved media of ``kinds`` (the model cannot take them) with a text notice."""
    replaced = 0
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        if any(block.get("type") in kinds for block in content):
            replaced += sum(block.get("type") in kinds for block in content)
            message["content"] = [
                {"type": "text", "text": _WITHHELD.get(block["type"], "[Media not sent]")}
                if block.get("type") in kinds else block
                for block in content
            ]
    return replaced


@dataclass
class TaskOutcome:
    """What one concurrent task did; ``done`` is False when it never started."""

    done: bool = False
    value: Any = None
    error: Exception | None = None
    elapsed_s: float = 0.0


def run_bounded(
    tasks: Sequence[Callable[[], Any]],
    *,
    max_workers: int = MAX_PARALLEL_EVIDENCE_REQUESTS,
    should_stop: Callable[[], bool] | None = None,
) -> list[TaskOutcome]:
    """Run the tasks with at most ``max_workers`` at a time and wait for all of them.

    Workers are daemon threads, so a slow provider call cannot hold up process exit. They only
    run the tasks: the caller alone touches the run's durable state. Once ``should_stop`` is
    true, tasks that have not started are left alone.
    """
    outcomes = [TaskOutcome() for _ in tasks]
    pending: queue.SimpleQueue[int] = queue.SimpleQueue()
    for index in range(len(tasks)):
        pending.put(index)

    def work() -> None:
        while True:
            try:
                index = pending.get_nowait()
            except queue.Empty:
                return
            if should_stop is not None and should_stop():
                return
            outcome = outcomes[index]
            started = perf_counter()
            try:
                outcome.value = tasks[index]()
            except Exception as error:  # noqa: BLE001 - The caller classifies provider errors.
                outcome.error = error
            outcome.elapsed_s = perf_counter() - started
            outcome.done = True

    workers = min(max(1, max_workers), len(tasks))
    if workers <= 1:
        work()
        return outcomes
    threads = [
        threading.Thread(target=work, daemon=True, name=f"frameflow-ai-evidence-{n}")
        for n in range(workers)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return outcomes
