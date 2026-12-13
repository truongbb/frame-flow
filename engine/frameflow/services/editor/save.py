"""Atomic editor draft persistence."""

from __future__ import annotations

import sqlite3

from frameflow.api.schemas.editor import EditorSaveRequest, EditorSaveResponse
from frameflow.db.connection import Database
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.artifacts import get_artifact_for_project
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.segments import (
    insert_segments,
    list_active_segments,
    tombstone_segments,
    update_segment,
)
from frameflow.db.repositories.sources import (
    get_source_video_for_project,
    set_localization_settings,
)
from frameflow.db.repositories.voice import list_voice_artifacts, set_voice_artifact_status
from frameflow.db.repositories.voice_tracks import mark_voice_track_stale
from frameflow.domain.enums import ArtifactKind, ArtifactStatus, VoiceArtifactStatus
from frameflow.domain.project import Project
from frameflow.domain.render import RenderSpec, RenderSpecValue
from frameflow.domain.types import new_id
from frameflow.errors import NotFound, ValidationFailed
from frameflow.jobs.batch_status import refresh_batch_status
from frameflow.services.editor.commands import apply_segment_commands
from frameflow.services.editor.invalidation import plan_invalidations
from frameflow.services.editor.state import load_editor_state


def validate_render_spec_assets(
    conn: sqlite3.Connection, *, project_id: str, spec: RenderSpecValue
) -> None:
    errors = {}
    for field, overlays in (("masks", spec.masks), ("watermarks", spec.watermarks)):
        if len({v.id for v in overlays}) != len(overlays):
            errors[f"render_spec.{field}"] = ["Duplicate overlay id"]
    for i, w in enumerate(spec.watermarks):
        if w.kind != "image" or w.image_artifact_id is None:
            continue
        a = get_artifact_for_project(conn, w.image_artifact_id, project_id)
        if a is None or a.kind != ArtifactKind.watermark or a.status != ArtifactStatus.ready:
            errors[f"render_spec.watermarks[{i}].image_artifact_id"] = [
                "Watermark artifact is missing or not ready"
            ]
    fid = spec.subtitle_style.font_artifact_id
    if fid:
        a = get_artifact_for_project(conn, fid, project_id)
        if a is None or a.kind != ArtifactKind.font or a.status != ArtifactStatus.ready:
            errors["render_spec.subtitle_style.font_artifact_id"] = [
                "Font artifact is missing or not ready"
            ]
    if errors:
        raise ValidationFailed("Invalid render assets", field_errors=errors)


def save_editor_draft(
    db: Database, *, project: Project, source_id: str, request: EditorSaveRequest
) -> EditorSaveResponse:
    with db.transaction() as tx:
        source = get_source_video_for_project(tx.conn, source_id, project.id)
        if source is None:
            raise NotFound("Source not found")
        new_revision = cas_editor_revision(
            tx,
            source.id,
            expected_editor_revision=request.expected_editor_revision,
            expected_active_extraction_id=request.expected_active_extraction_id,
        )
        active = (
            list_active_segments(tx.conn, source.active_extraction_id)
            if source.active_extraction_id
            else []
        )
        if request.commands and source.active_extraction_id is None:
            raise ValidationFailed(
                "No active extraction", field_errors={"commands": ["no active extraction"]}
            )
        result = apply_segment_commands(
            active,
            request.commands,
            extraction_id=source.active_extraction_id or "",
            source_video_id=source.id,
            duration_ms=source.duration_ms,
            now_iso=tx.now_iso,
        )
        validate_render_spec_assets(tx.conn, project_id=project.id, spec=request.render_spec)
        plan = plan_invalidations(
            active,
            result,
            old_settings=source.localization_settings,
            new_settings=request.localization_settings,
        )
        if result.tombstoned_ids:
            for row in active:
                if row.id in result.tombstoned_ids:
                    update_segment(
                        tx,
                        row.model_copy(update={"user_edited_at": row.user_edited_at or tx.now_iso}),
                    )
            tombstone_segments(tx, result.tombstoned_ids)
        for row in result.updated:
            old = next((s for s in active if s.id == row.id), None)
            if old and old.ordinal != row.ordinal:
                update_segment(tx, old.model_copy(update={"ordinal": row.ordinal + 1_000_000}))
        created_ids = {r.id for r in result.created}
        updated_ids = {r.id for r in result.updated}
        for row in result.segments:
            if row.id not in created_ids and (
                row.id in updated_ids or row.id in plan.translation_status
            ):
                update_segment(
                    tx,
                    row.model_copy(
                        update={
                            "translation_status": plan.translation_status.get(
                                row.id, row.translation_status
                            )
                        }
                    ),
                )
        insert_segments(
            tx,
            [
                r.model_copy(
                    update={
                        "translation_status": plan.translation_status.get(
                            r.id, r.translation_status
                        )
                    }
                )
                for r in result.created
            ],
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
        old_spec = get_render_spec(tx.conn, source.id)
        upsert_render_spec(
            tx,
            RenderSpec(
                id=old_spec.id if old_spec else new_id(),
                source_video_id=source.id,
                revision=new_revision,
                value=request.render_spec,
                updated_at=tx.now_iso,
            ),
        )
        if (
            request.localization_settings is not None
            and request.localization_settings != source.localization_settings
        ):
            set_localization_settings(tx, source.id, request.localization_settings)
        if source.batch_id and (
            result.review_status_changed or result.created or result.tombstoned_ids
        ):
            refresh_batch_status(tx, source.batch_id)
        state = load_editor_state(tx.conn, project=project, source_id=source.id)
    return EditorSaveResponse(state=state, id_map=result.id_map)
