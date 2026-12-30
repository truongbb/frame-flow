"""AI setup tools: extraction, separation, library voice selection and subtitle layout.

Job-backed tools use the media bridge's operation receipts: the first call queues one child
job, repeated delivery of the same command returns that job, and the coordinator resumes the
run when the job ends.
"""

from __future__ import annotations

import json
import sqlite3
import wave
from pathlib import Path
from typing import TYPE_CHECKING, Any

from frameflow.ai import media_bridge as media
from frameflow.ai.runs import assert_run_write, leased_run, update_step
from frameflow.db.repositories.extractions import get_extraction_config, upsert_extraction_config
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.db.repositories.voices import list_voices
from frameflow.domain.enums import ExtractionMode
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.render import default_render_spec_value
from frameflow.domain.time import format_utc
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.domain.voice import Voice
from frameflow.errors import ErrorCode, FrameFlowError, NotFound, ValidationFailed
from frameflow.media.voice_reference import (
    DURATION_TOLERANCE_MS,
    MAX_REFERENCE_MS,
    MIN_REFERENCE_MS,
    reference_duration_ms,
)
from frameflow.services.voices import safe_voice_file
from pydantic import ValidationError

if TYPE_CHECKING:
    from frameflow.api.context import AppContext
    from frameflow.db.connection import Transaction
    from frameflow.domain.job import Job

EXTRACTION_MODES = ("ocr", "asr", "hybrid")
SEPARATION_MUSIC_MODES = ("background_only", "background_plus_vocals")
_OCR_MODES = ("ocr", "hybrid")
_PENDING = ("created", "queued", "running")


def _voice_library_empty() -> dict[str, Any]:
    return {
        "status": "waiting_review",
        "issues": [
            {"type": "voice_library_empty", "detail": "Add a 3–15 s voice to the voice library"}
        ],
    }


def _operation_row(ctx: AppContext, run: dict[str, Any], tool: str) -> Any:
    row = (
        ctx.db.connection()
        .execute(
            "SELECT * FROM ai_media_operations WHERE run_id=? AND command_id=?",
            (run["id"], run["command_id"]),
        )
        .fetchone()
    )
    if row is not None and row["tool"] != tool:
        raise ValidationFailed("Operation token was reused for a different tool")
    return row


def _region(value: dict[str, Any] | None) -> NormalizedRect | None:
    from frameflow.services.setup import check_box

    if value is None:
        return None
    try:
        rect = NormalizedRect.model_validate(value)
    except ValidationError:
        raise ValidationFailed("The region must be a normalized x/y/width/height box") from None
    check_box(rect, "region")
    return rect


_REGION_TOLERANCE = 0.003


def _same_rect(a: NormalizedRect, b: NormalizedRect) -> bool:
    return all(
        abs(getattr(a, f) - getattr(b, f)) <= _REGION_TOLERANCE
        for f in ("x", "y", "width", "height")
    )


def subtitle_region_changed(conn: sqlite3.Connection, source: Any, spec: Any) -> bool:
    """The user drew or moved the subtitle box after the active subtitles were read from the video.

    Only a box the user owns counts, and only against an OCR/hybrid extraction (the ones that
    read a region). Then those subtitles describe another region and must be extracted again.
    """
    from frameflow.db.repositories.extractions import get_extraction

    if spec is None or not spec.subtitle_box_user_set or spec.subtitle_box is None:
        return False
    extraction = get_extraction(conn, source.active_extraction_id) if source.active_extraction_id else None
    if extraction is None or extraction.mode not in _OCR_MODES or extraction.region is None:
        return False
    return not _same_rect(extraction.region, spec.subtitle_box)


def extraction_attempted(conn: sqlite3.Connection, run_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM ai_media_operations WHERE run_id=? AND tool='run_extraction' LIMIT 1",
            (run_id,),
        ).fetchone()
        is not None
    )


def run_extraction(
    ctx: AppContext, run: dict[str, Any], *, mode: str, region: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Save the extraction config and queue ``extract``; on re-entry report the outcome.

    A subtitle box the user drew or moved is always the OCR search region: ``region`` and the
    saved extraction region yield to it.
    """
    row = _operation_row(ctx, run, "run_extraction")
    if row is not None:
        return _extraction_outcome(ctx, run, row)
    from frameflow.api.routes.tools import get_model_registry
    from frameflow.media.extraction.service import enqueue_extraction, prepare_extract_input

    if mode not in EXTRACTION_MODES:
        raise ValidationFailed("Extraction mode must be ocr, asr or hybrid")
    _, source = media.scoped_source(ctx, run)
    conn = ctx.db.connection()
    old = get_extraction_config(conn, source.id)
    rect = _region(region)
    spec = get_render_spec(conn, source.id)
    if mode in _OCR_MODES and spec is not None and spec.value.subtitle_box_user_set:
        rect = spec.value.subtitle_box or rect
    if rect is None and mode in _OCR_MODES:
        rect = (old.region if old else None) or (spec.value.subtitle_box if spec else None)
        if rect is None:
            raise ValidationFailed("OCR needs a subtitle region; pass region")
    if old is not None and old.mode == mode and old.region == rect:
        config = old
    elif old is not None:
        config = old.model_copy(
            update={
                "revision": old.revision + 1,
                "mode": ExtractionMode(mode),
                "region": rect,
                "source_hash": source.source_hash,
            }
        )
    else:
        config = ExtractionConfig(
            source_video_id=source.id,
            revision=1,
            source_hash=source.source_hash,
            mode=ExtractionMode(mode),
            region=rect,
            updated_at=format_utc(ctx.db.clock.now()),
        )
    # Pins are prepared outside the write transaction, like the Extract route.
    prepared = prepare_extract_input(conn, source, config, get_model_registry(ctx))
    payload = {
        "mode": mode,
        "region": rect.model_dump(mode="json") if rect else None,
        "base_editor_revision": source.editor_revision,
        "extraction_id": prepared.extraction_id,
    }

    def create(tx: Transaction) -> Job:
        current = get_extraction_config(tx.conn, source.id)
        if config is not old:
            upsert_extraction_config(tx, config, expected_revision=old.revision if old else None)
        elif current != old:
            raise ValidationFailed("The extraction config changed; call run_extraction again")
        job, _ = enqueue_extraction(
            tx,
            source_video_id=source.id,
            expected_config_revision=config.revision,
            source_hash=source.source_hash or "",
            prepared_input=prepared,
        )
        return job

    return media._operation(ctx, run, "run_extraction", payload, create)


def _extraction_outcome(ctx: AppContext, run: dict[str, Any], row: Any) -> dict[str, Any]:
    payload = json.loads(row["payload_json"])
    job = get_job(ctx.db.connection(), row["job_id"]) if row["job_id"] else None
    if job is None:
        raise NotFound("AI extraction job not found")
    if job.state in _PENDING:
        return {"status": "waiting_job", "job_id": job.id}
    extraction_id = payload["extraction_id"]
    if job.state == "completed":
        with ctx.db.transaction() as tx:
            adopt_extraction_revision(tx, run, job_id=job.id)
        _, source = media.scoped_source(ctx, run)
        result = media._operation(ctx, run, "run_extraction", payload, None)
        cues = list_active_segments(ctx.db.connection(), extraction_id)
        return {
            **result,
            "extraction_id": extraction_id,
            "active": source.active_extraction_id == extraction_id,
            "cue_count": len(cues),
            "applied_revision": source.editor_revision,
        }
    if job.state == "waiting_review" and job.error_code == ErrorCode.EXTRACTION_REPLACEMENT_PENDING:
        return {
            "status": "waiting_review",
            "reason": "New subtitles are ready, but the user edited cues of the active set.",
            "issues": [
                {
                    "type": "extraction_needs_approval",
                    "extraction_id": extraction_id,
                    "job_id": job.id,
                    "detail": "Approve or discard the new subtitles; user-edited cues are kept "
                    "until the user decides.",
                }
            ],
        }
    return {
        "status": "error",
        "job_id": job.id,
        "issues": [
            {
                "type": str(job.error_code or "extraction_failed"),
                "detail": job.error_detail or f"Extraction job {job.state}",
            }
        ],
    }


def adopt_extraction_revision(tx: Transaction, run: dict[str, Any], *, job_id: str) -> None:
    """Adopt the editor revision bump made by this run's own completed extract job.

    Activation by the extract handler bumps the editor revision by exactly one. The run takes
    that revision only when the bump is the sole change since the command queued the job, so
    any other edit still stops the run as a revision conflict. Updates ``run`` in place.
    """
    row = tx.conn.execute(
        "SELECT payload_json FROM ai_media_operations WHERE run_id=? AND job_id=? "
        "AND tool='run_extraction'",
        (run["id"], job_id),
    ).fetchone()
    job = get_job(tx.conn, job_id)
    if row is None or job is None or job.state != "completed":
        return
    payload = json.loads(row["payload_json"])
    base = payload["base_editor_revision"]
    current = leased_run(tx, run)
    source = get_source_video_for_project(tx.conn, run["source_id"], run["project_id"])
    if (
        source is not None
        and current["expected_editor_revision"] == base
        and source.active_extraction_id == payload["extraction_id"]
        and source.editor_revision == base + 1
    ):
        update_step(tx, run, expected_editor_revision=base + 1)
        current["expected_editor_revision"] = base + 1
    run["expected_editor_revision"] = current["expected_editor_revision"]


def audio_mix_is_users(source: Any, spec: Any) -> bool:
    """The user chose how the video sounds: with a preset, or by changing the default mix.

    The run then never switches the music mode. ``background_only`` drops the original voice,
    after which the user's "original volume" has no voice left to act on.
    """
    if source.preset_id is not None:
        return True
    default = default_render_spec_value().audio
    audio = spec.audio if spec is not None else default
    return bool(audio != default)


def run_separation(
    ctx: AppContext, run: dict[str, Any], *, music_mode: str | None = None
) -> dict[str, Any]:
    """Queue ``separate`` (music/background vs vocals) for the run's source.

    Once the stems are ready, the mix uses them: ``audio.music_mode`` becomes ``music_mode``
    (default ``background_only``). A mix the user chose is kept: with the original sound there
    is nothing to separate, and with a background mode that mode stays.
    """
    from frameflow.media.extraction.service import require_downloaded
    from frameflow.media.separation.service import enqueue_separation

    project, source = media.scoped_source(ctx, run)
    require_downloaded(source)
    if music_mode is not None and music_mode not in SEPARATION_MUSIC_MODES:
        raise ValidationFailed("music_mode must be background_only or background_plus_vocals")
    row = get_render_spec(ctx.db.connection(), source.id)
    spec = row.value if row is not None else None
    if audio_mix_is_users(source, spec):
        chosen = str((spec or default_render_spec_value()).audio.music_mode)
        if chosen not in SEPARATION_MUSIC_MODES:
            return {
                "status": "ok",
                "skipped": True,
                "music_mode": chosen,
                "detail": "The user chose to keep the original sound (with the original voices). "
                "Nothing was separated and the mix is unchanged; continue with the next step.",
            }
        music_mode = chosen

    def create(tx: Transaction) -> Job:
        current = get_source_video_for_project(tx.conn, source.id, project.id)
        if current is None:
            raise NotFound("Source not found")
        return enqueue_separation(tx, source=current, model_id=None, music_stream_index=None)

    result = media._operation(ctx, run, "run_separation", {"source_id": source.id}, create)
    if result["status"] == "ok":
        current = get_source_video_for_project(ctx.db.connection(), source.id, project.id)
        ids = current.separation_artifact_ids if current else None
        result = {**result, "separation": ids.model_dump(mode="json") if ids else None}
        if ids is not None:
            result["music_mode"] = _use_separation_in_mix(
                ctx, run, source.id, music_mode or "background_only"
            )
    return result


def _use_separation_in_mix(ctx: AppContext, run: dict[str, Any], source_id: str, mode: str) -> str:
    from frameflow.ai.tools import _update_render

    if mode not in SEPARATION_MUSIC_MODES:
        raise ValidationFailed("music_mode must be background_only or background_plus_vocals")
    prior = get_render_spec(ctx.db.connection(), source_id)
    base = prior.value if prior is not None else default_render_spec_value()
    if base.audio.music_mode == mode:
        return mode  # a repeated call changes nothing (and keeps preview reviews)
    value = base.model_dump(mode="json")
    value["audio"]["music_mode"] = mode
    _update_render(
        ctx,
        run,
        value,
        f"Separation ready: the mix uses {mode}",
        allow_create=True,
        allow_music_mode=True,
    )
    return mode


def _library(ctx: AppContext) -> list[tuple[Voice, dict[str, Any]]]:
    """Voice-library voices usable as a clone reference (3-15 s, with a transcript)."""
    conn = ctx.db.connection()
    usable = []
    root = Path(ctx.settings.app_data_dir)
    for voice in list_voices(conn):
        path = safe_voice_file(root, voice)
        if path is None:  # selecting it would be refused
            continue
        try:
            duration = reference_duration_ms(path)
        except (FrameFlowError, OSError, EOFError, wave.Error):
            continue
        # Same tolerance as upload: a 15.000 s clip may store a few milliseconds longer.
        low, high = (
            MIN_REFERENCE_MS - DURATION_TOLERANCE_MS,
            MAX_REFERENCE_MS + DURATION_TOLERANCE_MS,
        )
        if not voice.transcript or not low <= duration <= high:
            continue
        usable.append(
            (
                voice,
                {
                    "asset_id": voice.id,
                    "name": voice.name,
                    "duration_ms": duration,
                    "transcript": voice.transcript,
                },
            )
        )
    return usable


def list_voice_references(ctx: AppContext, run: dict[str, Any]) -> dict[str, Any]:
    references = [view for _, view in _library(ctx)]
    if not references:
        return _voice_library_empty()
    return {"status": "ok", "references": references}


def select_voice_reference(
    ctx: AppContext, run: dict[str, Any], *, asset_id: str
) -> dict[str, Any]:
    """Copy a library voice into the project and use it with the frozen engine (Setup → Voice semantics)."""
    from frameflow.ai.runs import run_voice_engine
    from frameflow.services.setup import freeze_source_voice_reference
    from frameflow.services.voices import copy_library_voice

    project, source = media.scoped_source(ctx, run)
    library = {asset.id: asset for asset, _ in _library(ctx)}
    if not library:
        return _voice_library_empty()
    asset = library.get(asset_id)
    if asset is None:
        raise ValidationFailed("Choose an asset_id returned by list_voice_references")
    assert asset.transcript is not None
    if source.localization_settings and source.localization_settings.voice.reference_artifact_id:
        voice = source.localization_settings.voice
        if voice.reference_sha256 == asset.sha256 and voice.reference_text == asset.transcript:
            return {
                "status": "ok",
                "applied_revision": source.editor_revision,
                "asset_id": asset_id,
                "voice": voice.model_dump(mode="json"),
            }
        raise ValidationFailed(
            "Keep the video's saved reference voice. Use Setup to replace it explicitly."
        )
    artifact_id, rel, dest = copy_library_voice(Path(ctx.settings.app_data_dir), project, asset)
    try:
        with ctx.db.transaction() as tx:
            source = assert_run_write(tx, run)
            revision, settings = freeze_source_voice_reference(
                tx,
                source,
                project_id=project.id,
                reference=(artifact_id, rel, asset.sha256, asset.transcript, asset.size_bytes),
                provider=run_voice_engine(run, tx.conn).value,
            )
            if revision != run["expected_editor_revision"]:
                update_step(tx, run, expected_editor_revision=revision)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    run["expected_editor_revision"] = revision
    return {
        "status": "ok",
        "applied_revision": revision,
        "asset_id": asset_id,
        "voice": settings.voice.model_dump(mode="json"),
    }


def _detected_region(ctx: AppContext, source: Any) -> Any:
    from frameflow.db.repositories.extractions import get_extraction
    from frameflow.media.extraction.cover import main_region_keyframes, stored_keyframes

    if not source.active_extraction_id:
        return None
    extraction = get_extraction(ctx.db.connection(), source.active_extraction_id)
    if extraction is None:
        return None
    found = main_region_keyframes(stored_keyframes(extraction.confidence_summary))
    return found[0] if found else None


def _tracked_caption_boxes(spec: Any) -> list[Any]:
    for mask in spec.masks:
        if mask.id == spec.subtitle_box_mask_id and mask.enabled:
            return [k.rect for k in mask.keyframes]
    return []


def _covers_captions(rect: dict[str, Any], captions: list[Any]) -> bool:
    """True when a mask would blur over where tracked captions appear (a caption band)."""
    try:
        x, y, w, h = (float(rect[k]) for k in ("x", "y", "width", "height"))
    except (KeyError, TypeError, ValueError):
        return False
    hits = 0
    for c in captions:
        ix = max(0.0, min(x + w, c.x + c.width) - max(x, c.x))
        iy = max(0.0, min(y + h, c.y + c.height) - max(y, c.y))
        if ix * iy >= 0.5 * c.width * c.height:
            hits += 1
    return hits > 0


def set_subtitle_layout(
    ctx: AppContext,
    run: dict[str, Any],
    *,
    subtitle_box: dict[str, Any],
    masks: list[dict[str, Any]],
    style: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    """Merge subtitle box, cover masks and style into the render spec (other fields kept)."""
    from frameflow.ai.tools import _update_render

    if not (
        isinstance(subtitle_box, dict)
        and isinstance(style, dict)
        and isinstance(masks, list)
        and all(isinstance(m, dict) for m in masks)
    ):
        raise ValidationFailed("subtitle_box/style are objects and masks a list of objects")
    _region(subtitle_box)
    _, source = media.scoped_source(ctx, run)
    detected = _detected_region(ctx, source)
    prior = get_render_spec(ctx.db.connection(), source.id)
    saved = prior.value.subtitle_box if prior is not None else None
    if detected is not None:
        # The saved box (set by extraction, perhaps moved by the user) or else where captions
        # were detected wins over a box the model picks.
        subtitle_box = (saved or detected).model_dump(mode="json")
    # A fresh ai_auto source has no render spec yet: start from the defaults.
    base = prior.value if prior is not None else default_render_spec_value()
    value = base.model_dump(mode="json")
    # User and preset masks are never removed. Masks an earlier AI layout call added are
    # replaced by this call's ``masks`` (they used to pile up run after run). The linked
    # caption cover is kept: its keyframes already blur each caption where it is.
    captions = _tracked_caption_boxes(base)
    for mask in masks:
        rect = mask.get("rect")
        if captions and isinstance(rect, dict) and _covers_captions(rect, captions):
            raise ValidationFailed(
                "The main caption region is already blurred while captions show, and captions "
                "elsewhere are left visible on purpose. Use masks only for static logos or "
                "watermarks."
            )
    kept = [m for m in value["masks"] if m.get("origin") != "ai"]
    existing = {(json.dumps(m["rect"], sort_keys=True), m["mode"]) for m in kept}
    covers = []
    for mask in masks:
        cover = {k: v for k, v in mask.items() if k not in ("id", "origin", "keyframes")}
        key = (json.dumps(cover.get("rect"), sort_keys=True), cover.get("mode"))
        if key in existing:
            continue
        existing.add(key)
        covers.append({**cover, "id": new_id(), "origin": "ai"})
    value.update(
        subtitle_box=subtitle_box,
        masks=kept + covers,
        subtitle_style={**value["subtitle_style"], **style},
    )
    keep = detected is not None and saved is not None
    return _update_render(ctx, run, value, reason, allow_create=True, keep_region=keep)
