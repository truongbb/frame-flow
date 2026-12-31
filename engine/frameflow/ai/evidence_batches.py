"""Bound inline media per model request without dropping unreviewed evidence."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from frameflow.errors import ValidationFailed

MAX_BATCH_MEDIA_BYTES = 1_500_000
# A run that needs several requests for its media splits it into chunks of about this size and
# reviews up to MAX_PARALLEL_EVIDENCE_REQUESTS of them at once: a provider answers a small chunk
# much faster than a big one, and the chunks do not depend on each other.
PARALLEL_BATCH_MEDIA_BYTES = 600_000
MAX_PARALLEL_EVIDENCE_REQUESTS = 3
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


def _request_with(
    messages: list[dict[str, Any]], selected: set[MediaKey],
) -> list[dict[str, Any]]:
    """The conversation with only the selected media blocks, each message labelled."""
    batch = []
    for mi, message in enumerate(messages):
        if not isinstance(message.get("content"), list):
            batch.append(message)
            continue
        content = []
        indices = []
        for bi, block in enumerate(message["content"]):
            if block.get("type") == "text":
                content.append(block)
            else:
                if (mi, bi) in selected:
                    indices.append(str(bi + 1))
                    content.append(block)
        if indices:
            label = "Attached media correspond to original content blocks " + ", ".join(indices)
            label += " of this tool result, in order. Keep these indices in observations."
            if content and content[0].get("type") == "text":
                content[0] = {**content[0], "text": content[0].get("text", "") + " " + label}
            else:
                content.insert(0, {"type": "text", "text": label})
        batch.append({**message, "content": content or [
            {"type": "text", "text": "[Media pending in a later evidence batch]"}
        ]})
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


def parallel_batch_request(
    messages: list[dict[str, Any]], selected: set[MediaKey], index: int, total: int,
) -> list[dict[str, Any]]:
    """An observation-only request for one chunk; the other chunks' media is left out."""
    batch = _request_with(messages, selected)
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
