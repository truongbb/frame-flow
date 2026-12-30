"""Per-video setup: one save for render spec, OCR region and localization (plan B §4.3/§4.4c)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from frameflow.db.connection import Database, Transaction
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.batches import bump_batch_revision
from frameflow.db.repositories.extractions import get_extraction_config, upsert_extraction_config
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.segments import list_active_segments, update_segment
from frameflow.db.repositories.sources import (
    get_source_video_for_project,
    set_localization_settings,
)
from frameflow.db.repositories.voice import list_voice_artifacts, set_voice_artifact_status
from frameflow.db.repositories.voice_tracks import mark_voice_track_stale
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, ArtifactStatus, ExtractionMode, VoiceArtifactStatus
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.hashing import sha256_json
from frameflow.domain.preset import LocalizationSettings, default_preset_value
from frameflow.domain.render import (
    RenderSpec,
    RenderSpecValue,
    carry_user_ownership,
    normalize_subtitle_box_masks,
)
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import NotFound, RevisionConflict, ValidationFailed
from frameflow.media.extraction.cover import apply_cover_scope, source_keyframes
from frameflow.services.editor.commands import apply_segment_commands
from frameflow.services.editor.invalidation import plan_invalidations
from frameflow.services.editor.save import validate_render_spec_assets, validate_voice_reference

if TYPE_CHECKING:
    from frameflow.api.schemas.setup import SetupPut

MIN_BOX_FRACTION = 0.01
OCR_MODES = (ExtractionMode.ocr, ExtractionMode.hybrid)


@dataclass(frozen=True)
class SetupResult:
    editor_revision: int
    extraction_config_revision: int | None
    render_spec_revision: int
    render_spec: RenderSpecValue
    localization_settings: LocalizationSettings | None


def default_localization_settings() -> LocalizationSettings:
    """Seeded free defaults (local translation and voice) for a source saved without a preset."""
    p = default_preset_value()
    return LocalizationSettings(
        voice=p.voice, translation_profile=p.translation_profile, fitting=p.fitting
    )


def check_box(box: NormalizedRect | None, field: str) -> None:
    if box is not None and (box.width < MIN_BOX_FRACTION or box.height < MIN_BOX_FRACTION):
        raise ValidationFailed(
            "The box is too small",
            field_errors={field: ["Width and height must be at least 1% of the frame"]},
        )


def apply_localization_change(
    tx: Transaction, source: SourceVideo, settings: LocalizationSettings
) -> None:
    """Store new settings and invalidate translations/voices exactly as an editor save does."""
    active = (
        list_active_segments(tx.conn, source.active_extraction_id)
        if source.active_extraction_id
        else []
    )
    result = apply_segment_commands(
        active,
        [],
        extraction_id=source.active_extraction_id or "",
        source_video_id=source.id,
        duration_ms=source.duration_ms,
        now_iso=tx.now_iso,
    )
    plan = plan_invalidations(
        active, result, old_settings=source.localization_settings, new_settings=settings
    )
    for seg in active:
        if seg.id in plan.translation_status:
            update_segment(
                tx, seg.model_copy(update={"translation_status": plan.translation_status[seg.id]})
            )
    if plan.stale_voice_segment_ids:
        vids = [
            v.id
            for v in list_voice_artifacts(
                tx.conn, list(plan.stale_voice_segment_ids), status=VoiceArtifactStatus.ready
            )
        ]
        if vids:
            set_voice_artifact_status(tx, vids, VoiceArtifactStatus.stale)
    if plan.voice_track_stale:
        mark_voice_track_stale(tx, source.id)
    set_localization_settings(tx, source.id, settings)


def _resolve_mode_and_region(
    request: SetupPut, config: ExtractionConfig | None, spec: RenderSpecValue
) -> tuple[ExtractionMode, NormalizedRect | None]:
    """The subtitle box is the OCR region: one box drives OCR, blur and placement."""
    if request.extraction_mode is not None:
        mode = ExtractionMode(request.extraction_mode)
    elif config is not None:
        mode = ExtractionMode(config.mode)
    else:
        mode = ExtractionMode.ocr if spec.subtitle_box is not None else ExtractionMode.asr
    region = request.extraction_region
    if region is None and mode in OCR_MODES:
        region = spec.subtitle_box
    if region is not None and spec.subtitle_box is not None and region != spec.subtitle_box:
        raise ValidationFailed(
            "Subtitle box and extraction region must match",
            field_errors={"extraction_region": ["Must match render_spec.subtitle_box"]},
        )
    return mode, region


def save_setup(db: Database, *, project_id: str, source_id: str, request: SetupPut) -> SetupResult:
    check_box(request.render_spec.subtitle_box, "render_spec.subtitle_box")
    check_box(request.extraction_region, "extraction_region")
    with db.transaction() as tx:
        source = get_source_video_for_project(tx.conn, source_id, project_id)
        if source is None:
            raise NotFound("Source not found")
        config = get_extraction_config(tx.conn, source.id)
        config_revision = config.revision if config else None
        if (
            source.editor_revision != request.expected_editor_revision
            or source.active_extraction_id != request.expected_active_extraction_id
            or config_revision != request.expected_extraction_config_revision
        ):
            raise RevisionConflict(
                current_revision=source.editor_revision,
                current_active_extraction_id=source.active_extraction_id,
                current_extraction_config_revision=config_revision,
            )
        old_spec = get_render_spec(tx.conn, source.id)
        settings = request.localization_settings
        if settings is None and source.localization_settings is None:
            settings = default_localization_settings()
        settings_changed = settings is not None and settings != source.localization_settings
        render_spec = apply_cover_scope(
            normalize_subtitle_box_masks(
                carry_user_ownership(
                    old_spec.value if old_spec else None,
                    request.render_spec,
                    request.library_style_fields,
                )
            ),
            source_keyframes(tx.conn, source.active_extraction_id),
        )
        validate_render_spec_assets(tx.conn, project_id=project_id, spec=render_spec)
        if settings_changed:
            assert settings is not None
            validate_voice_reference(tx.conn, project_id=project_id, settings=settings)
        mode, region = _resolve_mode_and_region(request, config, render_spec)
        config_changed = config is None or config.region != region or config.mode != mode
        spec_changed = old_spec is None or old_spec.value != render_spec
        if not (config_changed or settings_changed or spec_changed):
            assert old_spec is not None
            return SetupResult(
                source.editor_revision,
                config_revision,
                old_spec.revision,
                old_spec.value,
                source.localization_settings,
            )
        new_editor = cas_editor_revision(
            tx,
            source.id,
            expected_editor_revision=source.editor_revision,
            expected_active_extraction_id=source.active_extraction_id,
        )
        if settings_changed:
            assert settings is not None
            apply_localization_change(tx, source, settings)
        spec = upsert_render_spec(
            tx,
            RenderSpec(
                id=old_spec.id if old_spec else new_id(),
                source_video_id=source.id,
                revision=new_editor,
                value=render_spec,
                updated_at=tx.now_iso,
            ),
        )
        if source.batch_id:
            bump_batch_revision(tx, source.batch_id)  # setup status in the batch view may change
        new_config = config
        if config_changed:
            new_config = upsert_extraction_config(
                tx,
                ExtractionConfig(
                    source_video_id=source.id,
                    revision=config.revision + 1 if config else 1,
                    source_hash=source.source_hash,
                    mode=mode,
                    region=region,
                    sample_fps=config.sample_fps if config else 2.0,
                    ocr_merge_gap_ms=config.ocr_merge_gap_ms if config else 750,
                    asr_model_id=config.asr_model_id if config else None,
                    ocr_model_id=config.ocr_model_id if config else None,
                    updated_at=tx.now_iso,
                ),
                expected_revision=config_revision,
            )
        return SetupResult(
            new_editor,
            new_config.revision if new_config else None,
            spec.revision,
            spec.value,
            settings if settings_changed else source.localization_settings,
        )


def set_source_voice_reference(
    db: Database,
    *,
    project_id: str,
    source_id: str,
    expected_editor_revision: int,
    reference: tuple[str, str, str, str, int] | None,
    provider: str | None = None,
) -> tuple[int, LocalizationSettings]:
    """Freeze (or clear) the source's own reference voice under the editor-revision CAS.

    ``reference`` is ``(artifact_id, rel_path, sha256, transcript, size_bytes)`` of a normalized
    upload already stored in the project, or ``None`` to clear. The preset library is never
    touched: the source keeps its project copy like a batch-intake freeze does.
    """
    with db.transaction() as tx:
        source = get_source_video_for_project(tx.conn, source_id, project_id)
        if source is None:
            raise NotFound("Source not found")
        if source.editor_revision != expected_editor_revision:
            raise RevisionConflict(
                current_revision=source.editor_revision,
                current_active_extraction_id=source.active_extraction_id,
            )
        return freeze_source_voice_reference(
            tx, source, project_id=project_id, reference=reference, provider=provider
        )


def freeze_source_voice_reference(
    tx: Transaction,
    source: SourceVideo,
    *,
    project_id: str,
    reference: tuple[str, str, str, str, int] | None,
    provider: str | None = None,
) -> tuple[int, LocalizationSettings]:
    """In-transaction body of ``set_source_voice_reference``; the caller checked the revision.

    ``provider`` optionally switches the TTS provider in the same change (AI auto uses F5).
    """
    current = source.localization_settings or default_localization_settings()
    provider_update = {} if provider is None else {"provider": provider}
    if reference is None:
        voice = current.voice.model_copy(
            update={
                **provider_update,
                "reference_asset_id": None,
                "reference_artifact_id": None,
                "reference_sha256": None,
                "reference_text": None,
            }
        )
    else:
        artifact_id, rel_path, sha256, transcript, size_bytes = reference
        insert_artifact(
            tx,
            Artifact(
                id=artifact_id,
                project_id=project_id,
                source_video_id=source.id,
                kind=ArtifactKind.voice_reference,
                path=rel_path,
                sha256=sha256,
                size_bytes=size_bytes,
                producer_step="source_voice_reference",
                producer_config_hash=sha256_json({"source_id": source.id, "version": 1}),
                status=ArtifactStatus.ready,
                created_at=tx.now_iso,
            ),
        )
        voice = current.voice.model_copy(
            update={
                **provider_update,
                "reference_asset_id": None,
                "reference_artifact_id": artifact_id,
                "reference_sha256": sha256,
                "reference_text": transcript,
            }
        )
    settings = LocalizationSettings.model_validate(
        current.model_copy(update={"voice": voice}).model_dump()
    )
    if settings == source.localization_settings:
        return source.editor_revision, settings
    new_editor = cas_editor_revision(
        tx,
        source.id,
        expected_editor_revision=source.editor_revision,
        expected_active_extraction_id=source.active_extraction_id,
    )
    apply_localization_change(tx, source, settings)
    if source.batch_id:
        bump_batch_revision(tx, source.batch_id)
    return new_editor, settings
