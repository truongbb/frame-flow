"""Pure application of EditorDraft segment commands to the active set (M7 Task 2).

No I/O: the save service (Task 5) persists the result inside its one transaction.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from frameflow.api.schemas.editor import (
    CreateCommand,
    DeleteCommand,
    MergeCommand,
    PatchCommand,
    SegmentCommand,
    SplitCommand,
)
from frameflow.domain.enums import ReviewStatus, TranslationStatus
from frameflow.domain.segment import Segment, segment_content_hash, validate_active_segments
from frameflow.domain.types import new_id
from frameflow.errors import ValidationFailed

_NOT_NULL_PATCH_FIELDS = ("start_ms", "end_ms", "source_text", "voice_enabled", "review_status")
_INDEX_KEY = re.compile(r"^segments\[(\d+)\]\.(.+)$")


@dataclass(frozen=True)
class CommandResult:
    segments: list[Segment]  # final active set, sorted by start_ms, ordinals 0..n-1
    created: list[Segment]  # new rows that survive the save
    updated: list[Segment]  # pre-existing rows whose fields or ordinal changed
    tombstoned_ids: list[str]  # pre-existing ids removed by delete/split/merge
    id_map: dict[str, str]  # surviving draft_id -> new UUID
    source_text_changed: frozenset[str]  # pre-existing ids
    translated_text_changed: frozenset[str]
    timing_changed: frozenset[str]
    voice_enabled_changed: frozenset[str]
    review_status_changed: bool
    # IDs whose translated_text field was present in a command, including an explicit replay of
    # the same value. Invalidation needs the intent because value comparison alone loses it.
    translated_text_touched: frozenset[str] = frozenset()


@dataclass
class _Work:
    key: str  # durable id or draft id
    original: Segment | None
    seq: int  # stable tie-break for the working order
    start_ms: int
    end_ms: int
    source_text: str
    translated_text: str | None
    voice_enabled: bool
    translation_status: TranslationStatus
    review_status: ReviewStatus
    source_confidence: float | None = None
    region_id: str | None = None

    def order(self) -> tuple[int, int, int]:
        return (self.start_ms, self.end_ms, self.seq)


def _status_for(translated_text: str | None) -> TranslationStatus:
    return TranslationStatus.complete if translated_text is not None else TranslationStatus.pending


class _Engine:
    def __init__(self, active: Sequence[Segment], *, user_authored: bool = True) -> None:
        # A user's content edit marks the cue "edited". An AI's does not: that status (with
        # ``user_edited_at``) is what tells later AI runs and extractions which cues are the user's.
        self.edit_status = ReviewStatus.edited if user_authored else ReviewStatus.untouched
        self.work: dict[str, _Work] = {}
        self.seq = 0
        for s in active:
            self._add(
                _Work(
                    key=s.id,
                    original=s,
                    seq=0,
                    start_ms=s.start_ms,
                    end_ms=s.end_ms,
                    source_text=s.source_text,
                    translated_text=s.translated_text,
                    voice_enabled=s.voice_enabled,
                    translation_status=TranslationStatus(s.translation_status),
                    review_status=ReviewStatus(s.review_status),
                    source_confidence=s.source_confidence,
                    region_id=s.region_id,
                )
            )
        self.durable_ids = {s.id for s in active}
        self.claimed_drafts: set[str] = set()
        self.tombstoned: list[str] = []
        self.errors: dict[str, list[str]] = {}
        self.translated_text_touched: set[str] = set()

    def _add(self, w: _Work) -> None:
        w.seq = self.seq
        self.seq += 1
        self.work[w.key] = w

    def error(self, key: str, message: str) -> None:
        self.errors.setdefault(key, []).append(message)

    def remove(self, w: _Work) -> None:
        del self.work[w.key]
        if w.original is not None:
            self.tombstoned.append(w.key)

    def lookup(self, i: int, ref: str, field: str) -> _Work | None:
        w = self.work.get(ref)
        if w is None:
            self.error(f"commands[{i}].{field}", f"Unknown, removed or consumed segment reference: {ref}")
        return w

    def claim(self, i: int, draft_id: str, field: str) -> bool:
        if draft_id in self.claimed_drafts:
            self.error(f"commands[{i}].{field}", "Duplicate draft id")
            return False
        self.claimed_drafts.add(draft_id)
        return True

    def new(
        self,
        draft_id: str,
        *,
        start_ms: int,
        end_ms: int,
        source_text: str,
        translated_text: str | None,
        voice_enabled: bool,
        region_id: str | None = None,
    ) -> None:
        self._add(
            _Work(
                key=draft_id,
                original=None,
                seq=0,
                start_ms=start_ms,
                end_ms=end_ms,
                source_text=source_text,
                translated_text=translated_text,
                voice_enabled=voice_enabled,
                translation_status=_status_for(translated_text),
                review_status=self.edit_status,
                region_id=region_id,
            )
        )

    # --- commands ---------------------------------------------------------------------------

    def create(self, i: int, c: CreateCommand) -> None:
        if self.claim(i, c.draft_id, "draft_id"):
            self.new(
                c.draft_id,
                start_ms=c.start_ms,
                end_ms=c.end_ms,
                source_text=c.source_text,
                translated_text=c.translated_text,
                voice_enabled=c.voice_enabled,
            )

    def patch(self, i: int, c: PatchCommand) -> None:
        fields = c.model_fields_set - {"op", "id"}
        bad = False
        for f in _NOT_NULL_PATCH_FIELDS:
            if f in fields and getattr(c, f) is None:
                self.error(f"commands[{i}].{f}", "Must not be null")
                bad = True
        w = self.lookup(i, c.id, "id")
        if w is None or bad:
            return
        edited = False
        if c.start_ms is not None and c.start_ms != w.start_ms:
            w.start_ms, edited = c.start_ms, True
        if c.end_ms is not None and c.end_ms != w.end_ms:
            w.end_ms, edited = c.end_ms, True
        if c.source_text is not None and c.source_text != w.source_text:
            w.source_text, edited = c.source_text, True
            if "translated_text" not in fields:
                w.translation_status = TranslationStatus.stale
        if "translated_text" in fields:
            if w.original is not None:
                self.translated_text_touched.add(w.original.id)
            if c.translated_text != w.translated_text:
                edited = True
            w.translated_text = c.translated_text
            w.translation_status = _status_for(c.translated_text)
        if c.voice_enabled is not None:
            w.voice_enabled = c.voice_enabled
        if c.review_status is not None:
            w.review_status = ReviewStatus(c.review_status)
            # Approving the text is an explicit user confirmation that the currently
            # visible translation is acceptable, even when an earlier context/profile
            # change marked it stale. Do not promote an empty translation.
            if (
                c.review_status == "approved"
                and w.translated_text
                and w.translation_status
                in (TranslationStatus.stale, TranslationStatus.context_stale)
            ):
                w.translation_status = TranslationStatus.complete
        elif edited:
            w.review_status = self.edit_status

    def split(self, i: int, c: SplitCommand) -> None:
        w = self.lookup(i, c.id, "id")
        ok = w is not None
        if w is not None and not (w.start_ms < c.at_ms < w.end_ms):
            self.error(f"commands[{i}].at_ms", "Split time must be strictly inside the segment")
            ok = False
        ok = self.claim(i, c.left.draft_id, "left.draft_id") and ok
        ok = self.claim(i, c.right.draft_id, "right.draft_id") and ok
        if not ok or w is None:
            return
        self.remove(w)
        for part, start, end in ((c.left, w.start_ms, c.at_ms), (c.right, c.at_ms, w.end_ms)):
            self.new(
                part.draft_id,
                start_ms=start,
                end_ms=end,
                source_text=part.source_text,
                translated_text=part.translated_text,
                voice_enabled=w.voice_enabled,
                region_id=w.region_id,
            )

    def merge(self, i: int, c: MergeCommand) -> None:
        parents = [self.work.get(ref) for ref in c.ids]
        ok = True
        if any(p is None for p in parents) or len(set(c.ids)) != len(c.ids):
            self.error(f"commands[{i}].ids", "Unknown, removed, consumed or repeated reference")
            ok = False
        else:
            order = [w.key for w in sorted(self.work.values(), key=_Work.order)]
            positions = [order.index(ref) for ref in c.ids]
            if positions != list(range(positions[0], positions[0] + len(positions))):
                self.error(f"commands[{i}].ids", "Merge needs adjacent segments in ascending order")
                ok = False
        ok = self.claim(i, c.draft_id, "draft_id") and ok
        if not ok:
            return
        found = [p for p in parents if p is not None]
        for p in found:
            self.remove(p)
        self.new(
            c.draft_id,
            start_ms=found[0].start_ms,
            end_ms=found[-1].end_ms,
            source_text=c.source_text,
            translated_text=c.translated_text,
            voice_enabled=any(p.voice_enabled for p in found),
            region_id=found[0].region_id if all(p.region_id == found[0].region_id for p in found) else None,
        )

    def delete(self, i: int, c: DeleteCommand) -> None:
        w = self.lookup(i, c.id, "id")
        if w is not None:
            self.remove(w)


def _content(w: _Work) -> tuple[object, ...]:
    return (w.source_text, w.translated_text, w.start_ms, w.end_ms, w.voice_enabled)


def _original_content(s: Segment) -> tuple[object, ...]:
    return (s.source_text, s.translated_text, s.start_ms, s.end_ms, s.voice_enabled)


def apply_segment_commands(
    active: Sequence[Segment],
    commands: Sequence[SegmentCommand],
    *,
    extraction_id: str,
    source_video_id: str,
    duration_ms: int | None,
    now_iso: str,
    id_factory: Callable[[], str] = new_id,
    mark_user_edits: bool = True,
) -> CommandResult:
    """Apply commands in order; collect every error into one ValidationFailed."""
    eng = _Engine(active, user_authored=mark_user_edits)
    for i, cmd in enumerate(commands):
        if isinstance(cmd, CreateCommand):
            eng.create(i, cmd)
        elif isinstance(cmd, PatchCommand):
            eng.patch(i, cmd)
        elif isinstance(cmd, SplitCommand):
            eng.split(i, cmd)
        elif isinstance(cmd, MergeCommand):
            eng.merge(i, cmd)
        else:
            eng.delete(i, cmd)
    if eng.errors:
        raise ValidationFailed("Invalid editor commands", field_errors=eng.errors)

    survivors = sorted(eng.work.values(), key=_Work.order)
    for w in survivors:
        if w.start_ms >= w.end_ms:
            eng.error(f"segments[{w.key}].end_ms", "End must be after start")
    if eng.errors:
        raise ValidationFailed("Invalid segments", field_errors=eng.errors)

    id_map = {w.key: id_factory() for w in survivors if w.original is None}
    rows: list[Segment] = []
    created: list[Segment] = []
    updated: list[Segment] = []
    for ordinal, w in enumerate(survivors):
        orig = w.original
        content_changed = orig is None or _content(w) != _original_content(orig)
        if (
            orig is not None
            and not content_changed
            and orig.ordinal == ordinal
            and orig.translation_status == w.translation_status
            and orig.review_status == w.review_status
        ):
            rows.append(orig)
            continue
        # Sticky manual-edit provenance (R30): the last content edit, kept on status-only changes.
        user_edited_at: str | None
        if not mark_user_edits:
            user_edited_at = orig.user_edited_at if orig else None
        elif orig is None or content_changed:
            user_edited_at = now_iso
        else:
            user_edited_at = orig.user_edited_at
        row = Segment.model_validate(
            {
                "id": id_map.get(w.key, w.key),
                "extraction_id": orig.extraction_id if orig else extraction_id,
                "source_video_id": orig.source_video_id if orig else source_video_id,
                "ordinal": ordinal,
                "start_ms": w.start_ms,
                "end_ms": w.end_ms,
                "source_text": w.source_text,
                "translated_text": w.translated_text,
                "source_confidence": w.source_confidence,
                "region_id": w.region_id,
                "translation_status": w.translation_status,
                "review_status": w.review_status,
                "content_hash": segment_content_hash(
                    w.source_text, w.translated_text, w.start_ms, w.end_ms, w.voice_enabled
                ),
                "voice_enabled": w.voice_enabled,
                "updated_at": now_iso,
                "deleted_at": None,
                "user_edited_at": user_edited_at,
            }
        )
        rows.append(row)
        (created if orig is None else updated).append(row)

    try:
        validate_active_segments(rows, duration_ms)
    except ValidationFailed as e:
        rekeyed: dict[str, list[str]] = {}
        for key, messages in e.field_errors.items():
            m = _INDEX_KEY.match(key)
            if m:
                key = f"segments[{survivors[int(m.group(1))].key}].{m.group(2)}"
            rekeyed.setdefault(key, []).extend(messages)
        raise ValidationFailed("Invalid segments", field_errors=rekeyed) from None

    def changed(pick: Callable[[_Work, Segment], bool]) -> frozenset[str]:
        return frozenset(w.key for w in survivors if w.original is not None and pick(w, w.original))

    return CommandResult(
        segments=rows,
        created=created,
        updated=updated,
        tombstoned_ids=eng.tombstoned,
        id_map=id_map,
        source_text_changed=changed(lambda w, o: w.source_text != o.source_text),
        translated_text_changed=changed(lambda w, o: w.translated_text != o.translated_text),
        translated_text_touched=frozenset(eng.translated_text_touched),
        timing_changed=changed(lambda w, o: (w.start_ms, w.end_ms) != (o.start_ms, o.end_ms)),
        voice_enabled_changed=changed(lambda w, o: w.voice_enabled != o.voice_enabled),
        review_status_changed=bool(changed(lambda w, o: w.review_status != o.review_status)),
    )
