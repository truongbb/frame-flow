"""AI confirmation of OCR caption tracks.

OCR tracks are proposals. This module is the only path that turns a proposal into
an active subtitle region, and it requires fresh frame evidence from the current
AI run before adding any cover or label segments.
"""
from __future__ import annotations

import json
from typing import Any, cast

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
    default_render_spec_value,
)
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import NotFound, ValidationFailed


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
    track_ids = [r.get("track_id") for r in regions if isinstance(r, dict)]
    if len(track_ids) != len(set(track_ids)):
        raise ValidationFailed("Each OCR caption track may be confirmed only once")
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
        for entry in regions:
            if not isinstance(entry, dict):
                raise ValidationFailed("Each region must be an object")
            track_id = entry.get("track_id")
            kind = entry.get("kind")
            if not isinstance(track_id, str) or kind not in ("dialogue", "label", "scene"):
                raise ValidationFailed("Each region needs track_id and kind dialogue, label or scene")
            track = _track(extraction, track_id)
            rect = NormalizedRect.model_validate(track["rect"])
            existing_region = current_regions.get(track_id)
            if kind == "scene":
                # A reclassification removes any previously activated region/mask.
                current_regions.pop(track_id, None)
                changed = existing_region is not None
                if existing_region is not None and existing_region.mask_id:
                    masks = [m for m in masks if m.id != existing_region.mask_id]
                old_region_ids = [
                    s.id for s in active
                    if s.region_id == track_id and s.deleted_at is None
                    and s.user_edited_at is None
                    and s.review_status not in (ReviewStatus.edited, ReviewStatus.approved)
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
            voice = bool(entry.get("voice", kind == "dialogue")) if kind == "dialogue" else False
            style = entry.get("style")
            # Repeated confirmation is idempotent: update the existing track mask in place.
            mask_id = existing_region.mask_id if existing_region is not None and existing_region.mask_id else new_id()
            keyframes = [
                MaskKeyframe(
                    start_ms=int(c["start_ms"]),
                    end_ms=int(c["end_ms"]),
                    # Tracks read by older versions have no place for each cue.
                    rect=NormalizedRect.model_validate(c["rect"]) if c.get("rect") else rect,
                    glyph_height=c.get("glyph_height") if c.get("rect") else None,
                )
                for c in track.get("cues", [])
                if int(c["end_ms"]) > int(c["start_ms"])
            ]
            replacement = Mask(id=mask_id, rect=rect, mode=MaskMode.blur, blur_radius=20, keyframes=keyframes)
            masks = [m for m in masks if m.id != mask_id]
            masks.append(replacement)
            changed = changed or existing_region is None or replacement != next((m for m in base.masks if m.id == mask_id), None)
            current_regions[track_id] = SubtitleRegion(
                id=track_id, kind=kind, rect=rect, mask_id=mask_id,
                style=style, enabled=True, voice=voice,
            )
            translations = entry.get("translations", [])
            by_interval = {(int(c["start_ms"]), int(c["end_ms"])): c for c in translations if isinstance(c, dict)}
            for cue in track.get("cues", []):
                start, end = int(cue["start_ms"]), int(cue["end_ms"])
                # Repeated confirmation is idempotent. User-edited cues are retained
                # byte-for-byte; untouched main cues are assigned to the confirmed dialogue.
                existing = next((s for s in active if s.start_ms == start and s.end_ms == end and (s.region_id == track_id or (kind == "dialogue" and s.region_id is None))), None)
                translated_value = by_interval.get((start, end), {}).get("text")
                if translated_value is not None and not isinstance(translated_value, str):
                    raise ValidationFailed("Region translations must be strings")
                if existing is not None:
                    locked = bool(existing.user_edited_at or existing.review_status in (ReviewStatus.edited, ReviewStatus.approved))
                    if not locked:
                        translated_value = existing.translated_text if translated_value is None else translated_value
                        updated_text = str(cue.get("text", ""))
                        update_segment(tx, existing.model_copy(update={
                            "source_text": updated_text,
                            "translated_text": translated_value,
                            "translation_status": TranslationStatus.complete if translated_value else TranslationStatus.pending,
                            "content_hash": segment_content_hash(updated_text, translated_value, start, end, voice),
                            "region_id": track_id,
                            "voice_enabled": voice,
                            "updated_at": tx.now_iso,
                        }))
                        changed = True
                    continue
                translated = translated_value
                if translated is not None and not isinstance(translated, str):
                    raise ValidationFailed("Region translations must be strings")
                text = str(cue.get("text", ""))
                created.append(Segment(
                    id=new_id(), extraction_id=extraction.id, source_video_id=source.id,
                    ordinal=len(active) + len(created), start_ms=start, end_ms=end,
                    source_text=text, translated_text=translated, source_confidence=cue.get("confidence"),
                    translation_status=TranslationStatus.complete if translated else TranslationStatus.pending,
                    review_status=ReviewStatus.untouched, content_hash=segment_content_hash(text, translated, start, end, voice),
                    voice_enabled=voice, region_id=track_id, updated_at=tx.now_iso,
                ))
        value = base.model_copy(update={"subtitle_regions": list(current_regions.values()), "masks": masks})
        if value != base or created or changed:
            revision = cas_editor_revision(tx, source.id, expected_editor_revision=source.editor_revision, expected_active_extraction_id=source.active_extraction_id)
            update_step(tx, run, expected_editor_revision=revision)
            upsert_render_spec(tx, RenderSpec(id=prior.id if prior else new_id(), source_video_id=source.id, revision=revision, value=value, updated_at=tx.now_iso))
        if created:
            insert_segments(tx, created)
        rejected = [r.get("track_id") for r in regions if r.get("kind") == "scene"]
        if rejected:
            previous = [str(x) for x in cast(list[Any], extraction.confidence_summary.get("rejected_caption_tracks", []))]
            summary = {**extraction.confidence_summary, "rejected_caption_tracks": sorted(set(previous + [str(x) for x in rejected]))}
            update_extraction_result(tx, extraction.id, status=extraction.status, result_artifact_id=extraction.result_artifact_id, error_code=extraction.error_code, confidence_summary=summary, warnings=extraction.warnings, model_name=extraction.model_name, model_version=extraction.model_version)
    return {"status": "ok", "confirmed": [r.get("track_id") for r in regions if r.get("kind") != "scene"], "rejected_scene": [r.get("track_id") for r in regions if r.get("kind") == "scene"], "created_segments": len(created), "reason": reason}
