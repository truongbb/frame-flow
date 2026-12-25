"""One subtitle region per video: where the burned-in captions sit most of the time.

The Vietnamese line is shown there and only there is blurred, while a caption is on screen.
Captions elsewhere in the frame are left as they are (still translated and voiced), unless the
setup asks to hide them too (``subtitle_cover`` "all"): each is then blurred where it is.
"""

import sqlite3

from frameflow.db.connection import Transaction
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.render import (
    MaskKeyframe,
    RenderSpec,
    RenderSpecValue,
    default_render_spec_value,
    normalize_subtitle_box_masks,
)
from frameflow.domain.types import NormalizedRect, new_id

MIN_REGION_WIDTH = 0.9  # Vietnamese lines run longer than the Chinese they replace
MIN_REGION_HEIGHT = 0.08  # room for two lines


def _center_y(rect: NormalizedRect) -> float:
    return rect.y + rect.height / 2


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def _inside(rect: NormalizedRect, box: NormalizedRect) -> bool:
    slack = 0.005
    return (
        rect.x >= box.x - slack
        and rect.y >= box.y - slack
        and rect.x + rect.width <= box.x + box.width + slack
        and rect.y + rect.height <= box.y + box.height + slack
    )


def main_caption_group(keyframes: tuple[MaskKeyframe, ...]) -> list[MaskKeyframe]:
    """The keyframes of the caption position that is on screen the longest.

    A keyframe joins a group when its centre is near the group's mean centre, measured in
    the group's median caption height, so a few tall false detections cannot chain every
    position into one frame-sized group.
    """
    groups: list[list[MaskKeyframe]] = []
    for k in sorted(keyframes, key=lambda k: _center_y(k.rect)):
        last = groups[-1] if groups else None
        if last is not None:
            mean = sum(_center_y(g.rect) for g in last) / len(last)
            typical = _median([g.rect.height for g in last])
            if abs(_center_y(k.rect) - mean) <= max(0.02, 0.75 * typical):
                last.append(k)
                continue
        groups.append([k])
    if not groups:
        return []
    best = max(groups, key=lambda g: sum(k.end_ms - k.start_ms for k in g))
    return sorted(best, key=lambda k: k.start_ms)


def main_caption_region(group: list[MaskKeyframe]) -> NormalizedRect:
    """The group's extent, padded so the blur hides stroke edges and fits two Vietnamese lines.

    Boxes much taller than the group's typical caption (false detections) are left out.
    """
    typical = _median([k.rect.height for k in group])
    usable = [k for k in group if k.rect.height <= 1.5 * typical] or group
    left = min(k.rect.x for k in usable)
    top = min(k.rect.y for k in usable)
    right = max(k.rect.x + k.rect.width for k in usable)
    bottom = max(k.rect.y + k.rect.height for k in usable)
    pad = 0.5 * typical
    height = max(MIN_REGION_HEIGHT, bottom - top + 2 * pad)
    width = max(MIN_REGION_WIDTH, right - left + 2 * pad)
    cx, cy = (left + right) / 2, (top + bottom) / 2
    width, height = min(1.0, width), min(1.0, height)
    x = min(max(0.0, cx - width / 2), 1.0 - width)
    y = min(max(0.0, cy - height / 2), 1.0 - height)
    return NormalizedRect(x=x, y=y, width=width, height=height)


def main_region_keyframes(
    keyframes: tuple[MaskKeyframe, ...],
) -> tuple[NormalizedRect, list[MaskKeyframe]] | None:
    """The main caption region and its caption times (each keyframe's rect is the region)."""
    group = main_caption_group(keyframes)
    if not group:
        return None
    region = main_caption_region(group)
    # A caption slightly off the main position but still in the box is hidden by it as well.
    shown = [k for k in keyframes if k in group or _inside(k.rect, region)]
    shown.sort(key=lambda k: k.start_ms)
    return region, [MaskKeyframe(start_ms=k.start_ms, end_ms=k.end_ms, rect=region) for k in shown]


def stored_keyframes(confidence_summary: dict[str, object]) -> tuple[MaskKeyframe, ...]:
    raw = confidence_summary.get("subtitle_keyframes", [])
    if not isinstance(raw, list):
        return ()
    return tuple(MaskKeyframe.model_validate(k) for k in raw)


def source_keyframes(
    conn: sqlite3.Connection, active_extraction_id: str | None
) -> tuple[MaskKeyframe, ...]:
    """Every caption position the active extraction detected."""
    extraction = get_extraction(conn, active_extraction_id) if active_extraction_id else None
    return stored_keyframes(extraction.confidence_summary) if extraction else ()


def apply_cover_scope(
    value: RenderSpecValue, detected: tuple[MaskKeyframe, ...]
) -> RenderSpecValue:
    """Make the cover's ``elsewhere`` keyframes match ``value.subtitle_cover``."""

    def scoped(keyframes: list[MaskKeyframe]) -> list[MaskKeyframe]:
        main = [k for k in keyframes if not k.elsewhere]
        if value.subtitle_cover == "main" or value.subtitle_box is None:
            return main
        box = value.subtitle_box
        extra: list[MaskKeyframe] = []
        for k in sorted(detected, key=lambda k: k.start_ms):
            taken = [*main, *extra[-1:]]
            if (not main and _inside(k.rect, box)) or any(
                k.start_ms < o.end_ms and o.start_ms < k.end_ms for o in taken
            ):
                continue
            extra.append(k.model_copy(update={"elsewhere": True}))
        return sorted([*main, *extra], key=lambda k: k.start_ms)

    masks = [
        m.model_copy(update={"keyframes": scoped(m.keyframes)})
        if m.id == value.subtitle_box_mask_id and m.enabled
        else m
        for m in value.masks
    ]
    return value.model_copy(update={"masks": masks})


def expand_subtitle_cover(
    tx: Transaction,
    source_id: str,
    bounds: NormalizedRect | None,
    keyframes: tuple[MaskKeyframe, ...] = (),
) -> None:
    """Put the subtitle box (and its linked blur) on the main caption region.

    The blur's keyframes keep only the main region's caption times; their rect is the region.
    """
    found = main_region_keyframes(keyframes)
    if found is None:
        return
    source = get_source_video(tx.conn, source_id)
    if source is None:
        return
    region, timed = found
    spec = get_render_spec(tx.conn, source_id)
    value = spec.value if spec is not None else default_render_spec_value()
    value = normalize_subtitle_box_masks(value.model_copy(update={"subtitle_box": region}))
    masks = [
        m.model_copy(update={"keyframes": timed if m.enabled else []})
        if m.id == value.subtitle_box_mask_id
        else m
        for m in value.masks
    ]
    value = apply_cover_scope(value.model_copy(update={"masks": masks}), keyframes)
    if spec is not None and value == spec.value:
        return
    # Activation already advanced the editor revision in this transaction.
    upsert_render_spec(
        tx,
        RenderSpec(
            id=spec.id if spec is not None else new_id(),
            source_video_id=source_id,
            revision=source.editor_revision,
            value=value,
            updated_at=tx.now_iso,
        ),
    )
