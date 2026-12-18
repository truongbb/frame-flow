"""Keep the linked source-subtitle cover over all retained OCR caption positions."""

from frameflow.db.connection import Transaction
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.render import MaskKeyframe
from frameflow.domain.types import NormalizedRect


def expand_subtitle_cover(
    tx: Transaction,
    source_id: str,
    bounds: NormalizedRect | None,
    keyframes: tuple[MaskKeyframe, ...] = (),
) -> None:
    if bounds is None:
        return
    source = get_source_video(tx.conn, source_id)
    spec = get_render_spec(tx.conn, source_id)
    if source is None or spec is None or spec.value.subtitle_box_mask_id is None:
        return
    masks = []
    changed = False
    for mask in spec.value.masks:
        if mask.id == spec.value.subtitle_box_mask_id and mask.enabled:
            rect = mask.rect
            left, top = min(rect.x, bounds.x), min(rect.y, bounds.y)
            right = max(rect.x + rect.width, bounds.x + bounds.width)
            bottom = max(rect.y + rect.height, bounds.y + bounds.height)
            expanded = NormalizedRect(x=left, y=top, width=right - left, height=bottom - top)
            if expanded != rect or list(keyframes) != mask.keyframes:
                mask = mask.model_copy(update={"rect": expanded, "keyframes": list(keyframes)})
                changed = True
        masks.append(mask)
    if changed:
        # Activation already advanced the editor revision in this transaction.
        # Only enlarge the cover; the user's Vietnamese output box stays put.
        value = spec.value.model_copy(update={"masks": masks})
        upsert_render_spec(
            tx, spec.model_copy(update={"value": value, "revision": source.editor_revision})
        )
