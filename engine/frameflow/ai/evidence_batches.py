"""Bound inline media per model request without dropping unreviewed evidence."""

from __future__ import annotations

from typing import Any

from frameflow.errors import ValidationFailed

MAX_BATCH_MEDIA_BYTES = 1_500_000
BATCH_INSTRUCTION = (
    "Review only the media attached to this evidence batch. More requested media is still "
    "pending and will be sent in later batches. Reply with concise observations (at most "
    "400 words), preserving tool/evidence IDs, timestamps, transcribed words, and uncertainty. "
    "Do not call tools, edit content, finish the workflow, or mark a quality review as passed "
    "yet. Do not claim to have seen or heard pending media. These observations will be saved "
    "as text before the next batch; the raw media will not be sent again after success."
)


def select_batch(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], set[tuple[int, int]], bool]:
    """Select a prefix of media blocks; the durable history remains untouched."""
    media = [
        (mi, bi, block)
        for mi, message in enumerate(messages)
        if isinstance(message.get("content"), list)
        for bi, block in enumerate(message["content"])
        if block.get("type") != "text"
    ]
    selected: set[tuple[int, int]] = set()
    size = 0
    for mi, bi, block in media:
        length = len(block.get("data_base64", ""))
        if length > MAX_BATCH_MEDIA_BYTES:
            raise ValidationFailed(
                "A media sample exceeds the 1.5 MB request budget. Request a shorter audio "
                "excerpt or a smaller image before continuing. Pending evidence is kept."
            )
        if size + length > MAX_BATCH_MEDIA_BYTES:
            break
        selected.add((mi, bi))
        size += length
    remaining = len(selected) < len(media)
    if not media:
        return list(messages), selected, False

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
    if remaining:
        batch.append({"role": "user", "content": BATCH_INSTRUCTION})
    return batch, selected, remaining


def consume_batch(
    messages: list[dict[str, Any]], selected: set[tuple[int, int]],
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
