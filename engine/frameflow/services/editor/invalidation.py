"""Pure invalidation planning for an EditorDraft save (M7 Task 3).

Context radius and the "changed" rule are M4's (R9): this module only wraps
`compute_context_stale_ids` so that a timing patch that reorders a segment counts as a change
in both the old and the new ordering.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from frameflow.domain.enums import TranslationStatus
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.segment import Segment
from frameflow.media.localization.context import SegmentKey, compute_context_stale_ids
from frameflow.media.localization.translation import CONTEXT_WINDOW_N
from frameflow.services.editor.commands import CommandResult

_MOVED = "#moved:"


@dataclass(frozen=True)
class InvalidationPlan:
    translation_status: dict[str, TranslationStatus]  # final status overrides for surviving rows
    stale_voice_segment_ids: frozenset[str]  # their ready VoiceArtifacts become stale
    voice_track_stale: bool


def moved_segment_ids(old: Sequence[Segment], result: CommandResult) -> frozenset[str]:
    """Timing-patched segments whose position among the common segments changed."""
    new_ids = {s.id for s in result.segments}
    old_ids = {s.id for s in old}
    old_order = [s.id for s in old if s.id in new_ids]
    new_order = [s.id for s in result.segments if s.id in old_ids]
    old_pos = {i: p for p, i in enumerate(old_order)}
    new_pos = {i: p for p, i in enumerate(new_order)}
    return frozenset(i for i in result.timing_changed if old_pos.get(i) != new_pos.get(i))


def _key(s: Segment, moved: frozenset[str], side: str) -> SegmentKey:
    return SegmentKey(s.id + _MOVED + side if s.id in moved else s.id, s.source_text)


def plan_invalidations(
    old: Sequence[Segment],
    result: CommandResult,
    *,
    old_settings: LocalizationSettings | None,
    new_settings: LocalizationSettings | None,
) -> InvalidationPlan:
    moved = moved_segment_ids(old, result)
    before = [_key(s, moved, "before") for s in old]
    after = [_key(s, moved, "after") for s in result.segments]
    candidates = {
        c.split(_MOVED, 1)[0] for c in compute_context_stale_ids(before, after, n=CONTEXT_WINDOW_N)
    }
    candidates |= moved

    old_ids = {s.id for s in old}
    final = {s.id: s for s in result.segments}
    status: dict[str, TranslationStatus] = {}
    for sid in candidates:
        seg = final.get(sid)
        if (
            seg is not None
            and sid in old_ids
            and sid not in result.source_text_changed
            # Translated in this same save, so already against the neighbours' new text.
            and sid not in result.translated_text_changed
            and seg.translation_status == TranslationStatus.complete
        ):
            status[sid] = TranslationStatus.context_stale

    stale_voice: set[str] = set()
    voice_track_stale = False
    if new_settings is not None and new_settings != old_settings:
        old_profile = old_settings.translation_profile if old_settings else None
        old_voice = old_settings.voice if old_settings else None
        old_fitting = old_settings.fitting if old_settings else None
        if new_settings.translation_profile != old_profile:
            for seg in result.segments:
                if seg.translation_status in (
                    TranslationStatus.complete,
                    TranslationStatus.context_stale,
                ):
                    status[seg.id] = TranslationStatus.stale
        if new_settings.voice != old_voice:
            stale_voice |= set(final)
            voice_track_stale = True
        if new_settings.fitting != old_fitting:
            voice_track_stale = True

    stale_voice |= result.source_text_changed | result.translated_text_changed
    voice_track_stale = voice_track_stale or bool(
        result.created
        or result.tombstoned_ids
        or result.timing_changed
        or result.voice_enabled_changed
        or stale_voice
    )
    return InvalidationPlan(
        translation_status=status,
        stale_voice_segment_ids=frozenset(stale_voice),
        voice_track_stale=voice_track_stale,
    )
