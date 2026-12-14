from __future__ import annotations

from frameflow.db.connection import Database, Transaction
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.extractions import get_extraction_config, upsert_extraction_config
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.sources import get_source_video_for_project, set_localization_settings
from frameflow.domain.extraction import ExtractionConfig
from frameflow.domain.preset import LocalizationSettings, default_preset_value
from frameflow.domain.render import RenderSpec, RenderSpecValue
from frameflow.domain.types import new_id
from frameflow.errors import NotFound, RevisionConflict, ValidationFailed

def save_setup(db: Database, *, project_id: str, source_id: str, request) -> object:
    with db.transaction() as tx:
        source = get_source_video_for_project(tx.conn, source_id, project_id)
        if source is None:
            raise NotFound("Source not found")
        config = get_extraction_config(tx.conn, source.id)
        if source.editor_revision != request.expected_editor_revision or source.active_extraction_id != request.expected_active_extraction_id or (config.revision if config else None) != request.expected_extraction_config_revision:
            raise RevisionConflict(current_revision=source.editor_revision, current_active_extraction_id=source.active_extraction_id, details={"extraction_config_revision": config.revision if config else None})
        old_spec = get_render_spec(tx.conn, source.id)
        settings = request.localization_settings
        if settings is None and source.localization_settings is None:
            p = default_preset_value()
            settings = LocalizationSettings(voice=p.voice, translation_profile=p.translation_profile, fitting=p.fitting)
        old_region = config.region if config else None
        changed = old_region != request.extraction_region or (settings is not None and settings != source.localization_settings) or old_spec is None or old_spec.value != request.render_spec
        if not changed:
            return {"editor_revision": source.editor_revision, "extraction_config_revision": config.revision if config else None, "render_spec_revision": old_spec.revision if old_spec else source.editor_revision}
        new_editor = cas_editor_revision(tx, source.id, expected_editor_revision=source.editor_revision, expected_active_extraction_id=source.active_extraction_id)
        if settings is not None and settings != source.localization_settings:
            set_localization_settings(tx, source.id, settings)
        spec = upsert_render_spec(tx, RenderSpec(id=old_spec.id if old_spec else new_id(), source_video_id=source.id, revision=new_editor, value=request.render_spec, updated_at=tx.now_iso))
        new_config = config
        if old_region != request.extraction_region or (config is None and request.extraction_region is not None):
            mode = request.extraction_mode or (config.mode if config else ("ocr" if request.extraction_region is not None else "asr"))
            new_config = ExtractionConfig(source_video_id=source.id, revision=(config.revision + 1 if config else 1), source_hash=source.source_hash, mode=mode, region=request.extraction_region, sample_fps=config.sample_fps if config else 2.0, ocr_merge_gap_ms=config.ocr_merge_gap_ms if config else 750, asr_model_id=config.asr_model_id if config else None, ocr_model_id=config.ocr_model_id if config else None, updated_at=tx.now_iso)
            new_config = upsert_extraction_config(tx, new_config, expected_revision=config.revision if config else None)
        return {"editor_revision": new_editor, "extraction_config_revision": new_config.revision if new_config else None, "render_spec_revision": spec.revision}
