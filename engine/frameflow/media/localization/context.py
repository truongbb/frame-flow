"""Which neighbours of an edited cue lose their translation context (canonical R9)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from frameflow.media.localization.translation import CONTEXT_WINDOW_N


@dataclass(frozen=True)
class SegmentKey:
    id: str
    source_text: str


def compute_context_stale_ids(
    before: Sequence[SegmentKey], after: Sequence[SegmentKey], *, n: int = CONTEXT_WINDOW_N
) -> set[str]:
    """IDs present after the edit, not changed themselves, within n positions of a change."""
    before_text = {k.id: k.source_text for k in before}
    after_text = {k.id: k.source_text for k in after}
    changed_before = [i for i, k in enumerate(before) if after_text.get(k.id) != k.source_text]
    changed_after = [i for i, k in enumerate(after) if before_text.get(k.id) != k.source_text]
    changed_ids = {before[i].id for i in changed_before} | {after[i].id for i in changed_after}
    near: set[str] = set()
    for keys, positions in ((before, changed_before), (after, changed_after)):
        for p in positions:
            for q in range(max(0, p - n), min(len(keys), p + n + 1)):
                near.add(keys[q].id)
    return {i for i in near if i in after_text and i not in changed_ids}
