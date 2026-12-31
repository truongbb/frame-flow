"""One subtitle region per video: where the burned-in captions sit most of the time.

The Vietnamese line is shown there and only there is blurred, while a caption is on screen.
Captions elsewhere in the frame are left as they are (still translated and voiced), unless the
setup follows the captions (``subtitle_cover`` "follow"): each is then blurred and replaced where
it is.
"""

import sqlite3
from bisect import bisect_left, bisect_right, insort
from itertools import accumulate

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

# The subtitle box (where the Vietnamese line is placed) has room for longer, two-line text.
# The blur does not use it: each caption is covered at its own detected place (render plan).
MIN_REGION_WIDTH = 0.9  # Vietnamese lines run longer than the Chinese they replace
MIN_REGION_HEIGHT = 0.08  # room for two lines
GLYPH_HEIGHT_TOLERANCE = 0.3  # a caption's text is within ±30% of the dialogue's typical height


def _center_y(rect: NormalizedRect) -> float:
    return rect.y + rect.height / 2


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def main_caption_group(keyframes: tuple[MaskKeyframe, ...]) -> list[MaskKeyframe]:
    """The keyframes of the caption position that is on screen the longest.

    A keyframe joins a group when its centre is near the group's mean centre, measured in
    the group's median caption height, so a few tall false detections cannot chain every
    position into one frame-sized group.
    """
    groups: list[list[MaskKeyframe]] = []
    # The last group's running centre sum and sorted heights: one pass, not one per caption.
    centre_sum, heights = 0.0, list[float]()
    for k in sorted(keyframes, key=lambda k: _center_y(k.rect)):
        last = groups[-1] if groups else None
        if last is not None:
            mean = centre_sum / len(last)
            mid = len(heights) // 2
            typical = heights[mid] if len(heights) % 2 else (heights[mid - 1] + heights[mid]) / 2
            if abs(_center_y(k.rect) - mean) <= max(0.02, 0.75 * typical):
                last.append(k)
                centre_sum += _center_y(k.rect)
                insort(heights, k.rect.height)
                continue
        groups.append([k])
        centre_sum, heights = _center_y(k.rect), [k.rect.height]
    if not groups:
        return []
    best = max(groups, key=lambda g: sum(k.end_ms - k.start_ms for k in g))
    return sorted(best, key=lambda k: k.start_ms)


def main_caption_region(group: list[MaskKeyframe]) -> NormalizedRect:
    """The subtitle box: the group's extent, padded so it fits two Vietnamese lines.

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


def centred_in(rect: NormalizedRect, box: NormalizedRect) -> bool:
    """True when ``rect``'s centre is in ``box``: a two-line caption reaches above the box
    sized for the usual one-line dialogue, but is centred on it."""
    cx, cy = rect.x + rect.width / 2, _center_y(rect)
    return box.x <= cx <= box.x + box.width and box.y <= cy <= box.y + box.height


def glyph_of(k: MaskKeyframe) -> float:
    """One line's glyph height; a keyframe saved before OCR measured it has its rect's."""
    return k.glyph_height if k.glyph_height is not None else k.rect.height


def dialogue_sized(glyph: float, typical: float, *, measured: bool = True) -> bool:
    """True when text with this glyph height is about as tall as the dialogue's (posters and
    signs rarely are). ``measured`` False: the heights are of whole boxes, so a two-line
    caption (twice the height) is dialogue-sized as well."""
    if typical <= 0:
        return False
    ratio = glyph / typical
    if abs(ratio - 1) <= GLYPH_HEIGHT_TOLERANCE:
        return True
    return not measured and abs(ratio - 2) <= GLYPH_HEIGHT_TOLERANCE


def main_region_keyframes(
    keyframes: tuple[MaskKeyframe, ...],
) -> tuple[NormalizedRect, list[MaskKeyframe]] | None:
    """The main caption region (the subtitle box) and the captions its blur covers.

    Each keyframe keeps its own detected rectangle, including older detections that measured
    the caption's bounds but did not record the glyph height. A detection off the main position
    is covered only when it is centred in the box and its text is dialogue-sized.
    """
    group = main_caption_group(keyframes)
    if not group:
        return None
    region = main_caption_region(group)
    measured = all(k.glyph_height is not None for k in keyframes)
    typical = _median([glyph_of(k) for k in group])
    members = {id(k) for k in group}
    shown = [
        k
        for k in keyframes
        if id(k) in members
        or (
            centred_in(k.rect, region)
            and dialogue_sized(glyph_of(k), typical, measured=measured)
        )
    ]
    shown.sort(key=lambda k: k.start_ms)
    return region, shown


def stored_keyframes(confidence_summary: dict[str, object]) -> tuple[MaskKeyframe, ...]:
    """The extraction's caption keyframes, without static overlay lines (a disclaimer, a handle)
    that older extractions read as captions (``static_overlay``)."""
    from frameflow.media.extraction.static_overlay import without_static_captions

    raw = confidence_summary.get("subtitle_keyframes", [])
    if not isinstance(raw, list):
        return ()
    keyframes = [MaskKeyframe.model_validate(k) for k in raw]
    return tuple(without_static_captions(keyframes, confidence_summary.get("caption_tracks")))


def without_static_followed(
    spec: RenderSpecValue, confidence_summary: dict[str, object]
) -> RenderSpecValue:
    """The subtitle cover saved from an older extraction (its followed captions and its
    keyframes), without the static overlay lines that extraction took for captions.

    Applied on reading (render snapshot, preview, editor state): the stored spec is not changed,
    and the user's mask needs no edit for an existing video to render right."""
    from frameflow.media.extraction.static_overlay import without_static_captions

    mask = next((m for m in spec.masks if m.id == spec.subtitle_box_mask_id), None)
    if mask is None or not (mask.captions or mask.keyframes):
        return spec
    tracks = confidence_summary.get("caption_tracks")
    captions = without_static_captions(mask.captions, tracks)
    keyframes = without_static_captions(mask.keyframes, tracks)
    if captions == mask.captions and keyframes == mask.keyframes:
        return spec
    cleaned = mask.model_copy(update={"captions": captions, "keyframes": keyframes})
    return spec.model_copy(update={
        "masks": [cleaned if m.id == mask.id else m for m in spec.masks],
    })


def restore_caption_rects(
    spec: RenderSpecValue, confidence_summary: dict[str, object]
) -> RenderSpecValue:
    """Give old saved covers their captions' places back, from the active extraction.

    Older versions saved the subtitle box's cover with the wide box as every keyframe's rect.
    Each keyframe whose caption's place is unknown (``has_own_rect`` False) becomes one keyframe
    per detected caption on screen during it, at that caption's own rect and glyph height, timed
    as its cover was (one sample either side, never into a neighbour's): from then on it reads
    as a measured keyframe. One with no caption detected during it is left as it is. Followed
    captions lose the static overlay lines an older extraction took for captions.
    """
    from frameflow.media.render.caption_cover import caption_windows, has_own_rect

    spec = without_static_followed(spec, confidence_summary)
    mask = next((m for m in spec.masks if m.id == spec.subtitle_box_mask_id), None)
    if mask is None or all(has_own_rect(k, spec, mask) for k in mask.keyframes):
        return spec
    detected = stored_keyframes(confidence_summary)
    found = main_region_keyframes(detected) if detected else None
    if not found:
        return spec
    captions = sorted(found[1], key=lambda k: (k.start_ms, k.end_ms))
    timed = sorted(zip(caption_windows(captions), captions, strict=True), key=lambda t: t[0])
    # Ordered by window start (measured and unmeasured windows start differently), so both
    # searches below see sorted values.
    caption_times = [w for w, _ in timed]
    captions = [c for _, c in timed]
    starts = [start for start, _ in caption_times]
    latest = list(accumulate((end for _, end in caption_times), max))
    windows = caption_windows(mask.keyframes)
    keyframes: list[MaskKeyframe] = []
    for k, (start, end) in zip(mask.keyframes, windows, strict=True):
        if has_own_rect(k, spec, mask):
            keyframes.append(k)
            continue
        pieces = []
        for i in range(bisect_right(latest, start), bisect_left(starts, end)):
            c_start, c_end = caption_times[i]
            a, b = max(start, c_start), min(end, c_end)
            if b > a:
                c = captions[i]
                glyph = c.glyph_height if c.glyph_height is not None else c.rect.height
                pieces.append(MaskKeyframe(start_ms=a, end_ms=b, rect=c.rect, glyph_height=glyph))
        keyframes.extend(pieces or [k])
    keyframes.sort(key=lambda k: (k.start_ms, k.end_ms))
    # Two captions may share a moment (sampling): the later starts when the earlier ends.
    tidy: list[MaskKeyframe] = []
    for k in keyframes:
        if tidy and k.start_ms < tidy[-1].end_ms:
            if k.end_ms <= tidy[-1].end_ms:
                continue
            k = k.model_copy(update={"start_ms": tidy[-1].end_ms})
        tidy.append(k)
    if tidy == mask.keyframes:
        return spec
    return spec.model_copy(update={
        "masks": [m.model_copy(update={"keyframes": tidy}) if m.id == mask.id else m for m in spec.masks],
    })


def source_keyframes(
    conn: sqlite3.Connection, active_extraction_id: str | None
) -> tuple[MaskKeyframe, ...]:
    """Every caption position the active extraction detected."""
    extraction = get_extraction(conn, active_extraction_id) if active_extraction_id else None
    return stored_keyframes(extraction.confidence_summary) if extraction else ()


def apply_cover_scope(
    value: RenderSpecValue, detected: tuple[MaskKeyframe, ...]
) -> RenderSpecValue:
    """Give the cover every caption's place when it follows them (``subtitle_cover``)."""
    captions = list(detected) if value.subtitle_cover == "follow" else []
    masks = [
        m.model_copy(update={"captions": captions}) if m.id == value.subtitle_box_mask_id else m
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

    The blur's keyframes are the main region's captions, each at its own detected rect.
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
    # A box the user drew or moved stays theirs; the blur below still follows the captions.
    box = value.subtitle_box if value.subtitle_box_user_set and value.subtitle_box else region
    value = normalize_subtitle_box_masks(value.model_copy(update={"subtitle_box": box}))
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
