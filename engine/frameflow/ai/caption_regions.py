"""AI confirmation of OCR caption tracks.

OCR tracks are proposals. This module is the only path that turns a proposal into
an active subtitle region, and it requires fresh frame evidence from the current
AI run before adding any cover or name segments.

Kinds: "dialogue" (spoken lines, voiced), "name" (an on-screen character name or
introduction card: translated, shown in its own style, never voiced; stored as the
region kind "label") and "scene" (signs, posters, packaging... never translated or
covered). One OCR track may mix name cards with scene text, so a confirmation can
select just some of the track's cues.
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any, Literal, cast

from frameflow.ai.runs import update_step
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.extractions import get_extraction, update_extraction_result
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.segments import (
    insert_segments,
    list_active_segments,
    tombstone_segments,
    update_segment,
)
from frameflow.domain.enums import MaskMode, ReviewStatus, TranslationStatus
from frameflow.domain.render import (
    Mask,
    MaskKeyframe,
    RenderSpec,
    SubtitleRegion,
    SubtitleStyle,
    default_render_spec_value,
    name_caption_style,
)
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import NotFound, ValidationFailed
from pydantic import ValidationError


def _evidence(ctx: Any, run: dict[str, Any], evidence_ids: list[str]) -> None:
    if not evidence_ids:
        raise ValidationFailed("Confirming a caption region requires recent frame evidence")
    for evidence_id in set(evidence_ids):
        row = ctx.db.connection().execute(
            "SELECT * FROM ai_evidence WHERE id=? AND run_id=?", (evidence_id, run["id"])
        ).fetchone()
        if row is None or row["kind"] != "frame" or row["subject_id"] != run["source_id"]:
            raise ValidationFailed("Region evidence must be a source frame from this AI run")
        if row["editor_revision"] != run["expected_editor_revision"]:
            raise ValidationFailed("Region evidence is stale; inspect current frames first")
        metadata = json.loads(row["metadata_json"])
        if metadata.get("created_turn", -1) >= run["turn_count"]:
            raise ValidationFailed("Inspect returned frame evidence before confirming regions")


def _track(extraction: Any, track_id: str) -> dict[str, Any]:
    tracks = extraction.confidence_summary.get("caption_tracks", [])
    track = next((t for t in tracks if isinstance(t, dict) and t.get("id") == track_id), None)
    if track is None:
        raise ValidationFailed(f"Unknown OCR caption track: {track_id}")
    return track


# What the AI may call a track, and the region kind each is stored as.
_KINDS = {"dialogue": "dialogue", "name": "label", "label": "label", "scene": "scene"}
# A track whose name cards sit in several places becomes one region per place.
_PLACE_SEPARATOR = "~"


def _family(region_ids: Iterable[str], track_id: str) -> set[str]:
    """Ids of the regions made from one OCR track."""
    return {r for r in region_ids if r == track_id or r.startswith(f"{track_id}{_PLACE_SEPARATOR}")}


def _union(rects: list[NormalizedRect]) -> NormalizedRect:
    left, top = min(r.x for r in rects), min(r.y for r in rects)
    right, bottom = max(r.x + r.width for r in rects), max(r.y + r.height for r in rects)
    return NormalizedRect(x=left, y=top, width=max(1e-6, right - left), height=max(1e-6, bottom - top))


def _intersects(a: NormalizedRect, b: NormalizedRect) -> bool:
    return min(a.x + a.width, b.x + b.width) > max(a.x, b.x) and min(a.y + a.height, b.y + b.height) > max(a.y, b.y)


def _cue_rect(cue: dict[str, Any], track_rect: NormalizedRect) -> NormalizedRect:
    # Tracks read by older versions have no place for each cue.
    return NormalizedRect.model_validate(cue["rect"]) if cue.get("rect") else track_rect


def _interval(cue: Any) -> tuple[int, int]:
    try:
        return int(cue["start_ms"]), int(cue["end_ms"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValidationFailed("Each selected cue needs integer start_ms and end_ms") from exc


def _selected_cues(track: dict[str, Any], entry: dict[str, Any], track_id: str) -> list[dict[str, Any]]:
    """The track cues this confirmation covers: all of them, or the ones listed in ``cues``."""
    cues = [c for c in track.get("cues", []) if int(c["end_ms"]) > int(c["start_ms"])]
    wanted = entry.get("cues")
    if wanted is None:
        return cues
    if not isinstance(wanted, list) or not wanted:
        raise ValidationFailed("cues must list at least one {start_ms, end_ms} of the track")
    keys = {_interval(w) for w in wanted}
    known = {_interval(c) for c in cues}
    unknown = sorted(keys - known)
    if unknown:
        raise ValidationFailed(
            f"Track {track_id} has no cue at {unknown[:5]}; copy start_ms/end_ms from caption_tracks"
        )
    return [c for c in cues if _interval(c) in keys]


def _overlap(a: NormalizedRect, b: NormalizedRect) -> float:
    return max(0.0, min(a.x + a.width, b.x + b.width) - max(a.x, b.x)) * max(
        0.0, min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
    )


def _places(
    track_id: str,
    cues: list[dict[str, Any]],
    track_rect: NormalizedRect,
    existing: dict[str, SubtitleRegion],
) -> list[tuple[str, NormalizedRect, list[dict[str, Any]]]]:
    """Group name cards by where they sit, so each translation is drawn over its own card.

    A place keeps the id of the existing region of this track it overlaps most, so a repeated
    confirmation never swaps two cards' regions (and their styles); new places take free ids.
    """
    clusters: list[list[tuple[NormalizedRect, dict[str, Any]]]] = []
    for cue in cues:
        rect = _cue_rect(cue, track_rect)
        touching = [c for c in clusters if _intersects(_union([r for r, _ in c]), rect)]
        merged = [(rect, cue)] + [item for c in touching for item in c]
        clusters = [c for c in clusters if not any(c is t for t in touching)] + [merged]
    clusters.sort(key=lambda c: min(int(cue["start_ms"]) for _, cue in c))
    rects = [_union([r for r, _ in cluster]) for cluster in clusters]
    ids: list[str | None] = [None] * len(clusters)
    pairs = sorted(
        ((_overlap(rect, region.rect), n, region_id) for n, rect in enumerate(rects) for region_id, region in existing.items()),
        key=lambda p: (-p[0], p[1], p[2]),
    )
    used: set[str] = set()
    for area, n, region_id in pairs:
        if area > 0 and ids[n] is None and region_id not in used:
            ids[n] = region_id
            used.add(region_id)
    taken = used | set(existing)
    candidates = (track_id if k == 1 else f"{track_id}{_PLACE_SEPARATOR}{k}" for k in range(1, 10_000))
    for n in range(len(ids)):
        if ids[n] is None:
            ids[n] = next(c for c in candidates if c not in taken)
            taken.add(cast(str, ids[n]))
    return [
        (cast(str, ids[n]), rects[n], sorted((cue for _, cue in cluster), key=_interval))
        for n, cluster in enumerate(clusters)
    ]


def _region_style(
    raw: Any, kind: str, existing: SubtitleRegion | None, main: SubtitleStyle
) -> SubtitleStyle | None:
    default = name_caption_style(main) if kind == "label" else None
    keep = existing.style if existing is not None and existing.kind == kind else default
    if raw is None:
        # A repeated confirmation keeps the style the region has (perhaps the user's).
        return keep
    if not isinstance(raw, dict):
        raise ValidationFailed("Region style must be an object of SubtitleStyle fields")
    try:
        return SubtitleStyle.model_validate({**(keep or main).model_dump(), **raw})
    except ValidationError as exc:
        raise ValidationFailed(f"Invalid region style: {exc.errors()[0].get('msg', exc)}") from exc


def _locked(segment: Segment) -> bool:
    return bool(segment.user_edited_at or segment.review_status in (ReviewStatus.edited, ReviewStatus.approved))


def set_caption_regions(
    ctx: Any,
    run: dict[str, Any],
    *,
    regions: list[dict[str, Any]],
    evidence_ids: list[str],
    reason: str,
) -> dict[str, Any]:
    """Activate AI-confirmed OCR tracks; scene tracks are remembered but never covered."""
    if not reason.strip() or not isinstance(regions, list) or not regions:
        raise ValidationFailed("Provide at least one caption region and a reason")
    if not all(isinstance(r, dict) for r in regions):
        raise ValidationFailed("Each region must be an object")
    track_ids = [r.get("track_id") for r in regions]
    if len(track_ids) != len(set(track_ids)):
        raise ValidationFailed("Each OCR caption track may be confirmed only once")
    for entry in regions:
        if not isinstance(entry.get("track_id"), str) or _KINDS.get(str(entry.get("kind"))) is None:
            raise ValidationFailed("Each region needs track_id and kind dialogue, name or scene")
    _evidence(ctx, run, evidence_ids)
    with ctx.db.transaction() as tx:
        from frameflow.ai.runs import assert_run_write
        source = assert_run_write(tx, run)
        if source is None or source.active_extraction_id is None:
            raise NotFound("Source or active extraction not found")
        extraction = get_extraction(tx.conn, source.active_extraction_id)
        if extraction is None:
            raise NotFound("Active extraction not found")
        prior = get_render_spec(tx.conn, source.id)
        base = prior.value if prior else default_render_spec_value()
        current_regions = {r.id: r for r in base.subtitle_regions}
        masks = list(base.masks)
        active = list_active_segments(tx.conn, extraction.id)
        created: list[Segment] = []
        changed = False
        confirmed: dict[str, list[str]] = {}
        untranslated: list[dict[str, Any]] = []
        for entry in regions:
            track_id = cast(str, entry["track_id"])
            kind = _KINDS[str(entry["kind"])]
            track = _track(extraction, track_id)
            rect = NormalizedRect.model_validate(track["rect"])
            family = _family(current_regions, track_id)
            if kind == "scene":
                # A reclassification removes any previously activated region/mask.
                for region_id in family:
                    removed = current_regions.pop(region_id)
                    changed = True
                    if removed.mask_id:
                        masks = [m for m in masks if m.id != removed.mask_id]
                old_region_ids = [
                    s.id for s in active
                    if s.region_id in family and s.deleted_at is None and not _locked(s)
                ]
                if old_region_ids:
                    tombstone_segments(tx, old_region_ids)
                # If this candidate was the legacy main track, disable its timed cover.
                if base.subtitle_box is not None:
                    ix = max(0.0, min(base.subtitle_box.x + base.subtitle_box.width, rect.x + rect.width) - max(base.subtitle_box.x, rect.x))
                    iy = max(0.0, min(base.subtitle_box.y + base.subtitle_box.height, rect.y + rect.height) - max(base.subtitle_box.y, rect.y))
                    if ix * iy > 0:
                        prior_mask = next((m for m in masks if m.id == base.subtitle_box_mask_id), None)
                        if prior_mask is not None and (prior_mask.enabled or prior_mask.keyframes or prior_mask.captions):
                            changed = True
                        masks = [m.model_copy(update={"enabled": False, "keyframes": [], "captions": []}) if m.id == base.subtitle_box_mask_id else m for m in masks]
                continue
            selected = _selected_cues(track, entry, track_id)
            if not selected:
                raise ValidationFailed(f"Track {track_id} has no cue to confirm")
            places = (
                [(track_id, rect, selected)] if kind == "dialogue"
                else _places(track_id, selected, rect, {r: current_regions[r] for r in family})
            )
            place_ids = {place_id for place_id, _, _ in places}
            voice = bool(entry.get("voice", True)) if kind == "dialogue" else False
            translations = entry.get("translations", [])
            if not isinstance(translations, list):
                raise ValidationFailed("translations must be a list of {start_ms, end_ms, text}")
            by_interval = {_interval(c): c for c in translations if isinstance(c, dict)}
            kept: set[str] = set()
            for place_id, place_rect, cues in places:
                existing_region = current_regions.get(place_id)
                # Repeated confirmation is idempotent: update the existing track mask in place.
                mask_id = existing_region.mask_id if existing_region is not None and existing_region.mask_id else new_id()
                keyframes = [
                    MaskKeyframe(
                        start_ms=int(c["start_ms"]),
                        end_ms=int(c["end_ms"]),
                        rect=_cue_rect(c, place_rect),
                        glyph_height=c.get("glyph_height") if c.get("rect") else None,
                    )
                    for c in cues
                ]
                replacement = Mask(id=mask_id, rect=place_rect, mode=MaskMode.blur, blur_radius=20, keyframes=keyframes)
                masks = [m for m in masks if m.id != mask_id]
                masks.append(replacement)
                changed = changed or existing_region is None or replacement != next((m for m in base.masks if m.id == mask_id), None)
                same_kind = existing_region is not None and existing_region.kind == kind
                current_regions[place_id] = SubtitleRegion(
                    id=place_id, kind=cast(Literal["dialogue", "label"], kind), rect=place_rect, mask_id=mask_id,
                    style=_region_style(entry.get("style"), kind, existing_region, base.subtitle_style),
                    # The user may have hidden a region; a repeated confirmation keeps that.
                    enabled=existing_region.enabled if same_kind and existing_region is not None else True,
                    voice=voice,
                )
                for cue in cues:
                    start, end = _interval(cue)
                    # Repeated confirmation is idempotent. User-edited cues are retained
                    # byte-for-byte; untouched main cues are assigned to the confirmed dialogue.
                    existing = next((s for s in active if s.start_ms == start and s.end_ms == end and s.id not in kept and (s.region_id in family or s.region_id == place_id or (kind == "dialogue" and s.region_id is None))), None)
                    translated_value = by_interval.get((start, end), {}).get("text")
                    if translated_value is not None and not isinstance(translated_value, str):
                        raise ValidationFailed("Region translations must be strings")
                    text = str(cue.get("text", ""))
                    if existing is not None:
                        kept.add(existing.id)
                        if _locked(existing):
                            # The user's text stays; a name card moves to its place and is
                            # never voiced (the flag is not the user's text).
                            if kind == "label" and (existing.region_id != place_id or existing.voice_enabled):
                                update_segment(tx, existing.model_copy(update={
                                    "region_id": place_id,
                                    "voice_enabled": False,
                                    "content_hash": segment_content_hash(existing.source_text, existing.translated_text, start, end, False),
                                    "updated_at": tx.now_iso,
                                }))
                                changed = True
                            continue
                        translated_value = existing.translated_text if translated_value is None else translated_value
                    if kind == "label" and not (translated_value or "").strip():
                        untranslated.append({"track_id": track_id, "start_ms": start, "end_ms": end, "text": text})
                        continue
                    if existing is not None:
                        update_segment(tx, existing.model_copy(update={
                            "source_text": text,
                            "translated_text": translated_value,
                            "translation_status": TranslationStatus.complete if translated_value else TranslationStatus.pending,
                            "content_hash": segment_content_hash(text, translated_value, start, end, voice),
                            "region_id": place_id,
                            "voice_enabled": voice,
                            "updated_at": tx.now_iso,
                        }))
                        changed = True
                        continue
                    created.append(Segment(
                        id=new_id(), extraction_id=extraction.id, source_video_id=source.id,
                        ordinal=len(active) + len(created), start_ms=start, end_ms=end,
                        source_text=text, translated_text=translated_value, source_confidence=cue.get("confidence"),
                        translation_status=TranslationStatus.complete if translated_value else TranslationStatus.pending,
                        review_status=ReviewStatus.untouched, content_hash=segment_content_hash(text, translated_value, start, end, voice),
                        voice_enabled=voice, region_id=place_id, updated_at=tx.now_iso,
                    ))
            if entry.get("cues") is not None:
                # Cues of this track left out now (e.g. scene text read in the same place) go.
                dropped = [
                    s.id for s in active
                    if (s.region_id in family or s.region_id in place_ids)
                    and s.id not in kept and s.deleted_at is None and not _locked(s)
                ]
                if dropped:
                    tombstone_segments(tx, dropped)
                    changed = True
            # Regions of this track this confirmation no longer has (fewer places), unless a
            # user-edited cue left out of it still shows there.
            still_shown = {
                s.region_id for s in active
                if s.region_id in family and s.id not in kept and s.deleted_at is None and _locked(s)
            }
            for region_id in family - place_ids - still_shown:
                removed = current_regions.pop(region_id)
                changed = True
                if removed.mask_id:
                    masks = [m for m in masks if m.id != removed.mask_id]
            confirmed[track_id] = sorted(place_ids)
        if untranslated:
            raise ValidationFailed(
                "Name captions are shown translated: give translations[] with the Vietnamese "
                "text for every selected name cue (start_ms, end_ms, text)",
                details={"untranslated_cues": untranslated[:20], "untranslated_count": len(untranslated)},
            )
        value = base.model_copy(update={"subtitle_regions": list(current_regions.values()), "masks": masks})
        if value != base or created or changed:
            revision = cas_editor_revision(tx, source.id, expected_editor_revision=source.editor_revision, expected_active_extraction_id=source.active_extraction_id)
            update_step(tx, run, expected_editor_revision=revision)
            upsert_render_spec(tx, RenderSpec(id=prior.id if prior else new_id(), source_video_id=source.id, revision=revision, value=value, updated_at=tx.now_iso))
        if created:
            insert_segments(tx, created)
        if created or changed:
            # Keep the active cues in time order: each region's cues are checked by ordinal.
            current = list_active_segments(tx.conn, extraction.id)
            ordered = sorted(current, key=lambda row: (row.start_ms, row.end_ms, row.ordinal))
            for ordinal, row in enumerate(ordered):
                if row.ordinal != ordinal:
                    update_segment(tx, row.model_copy(update={"ordinal": ordinal}))
        rejected = [str(r["track_id"]) for r in regions if _KINDS[str(r["kind"])] == "scene"]
        previous = [str(x) for x in cast(list[Any], extraction.confidence_summary.get("rejected_caption_tracks", []))]
        now_rejected = sorted((set(previous) - set(confirmed)) | set(rejected))
        if now_rejected != sorted(set(previous)):
            summary = {**extraction.confidence_summary, "rejected_caption_tracks": now_rejected}
            update_extraction_result(tx, extraction.id, status=extraction.status, result_artifact_id=extraction.result_artifact_id, error_code=extraction.error_code, confidence_summary=summary, warnings=extraction.warnings, model_name=extraction.model_name, model_version=extraction.model_version)
    return {"status": "ok", "confirmed": list(confirmed), "regions": confirmed, "rejected_scene": rejected, "created_segments": len(created), "reason": reason}
