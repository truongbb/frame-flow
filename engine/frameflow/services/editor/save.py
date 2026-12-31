"""Atomic editor draft persistence."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence

from frameflow.api.schemas.editor import (
    EditorSaveRequest,
    EditorSaveResponse,
    MergeCommand,
    SegmentCommand,
)
from frameflow.db.connection import Database, Transaction
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.artifacts import get_artifact_for_project
from frameflow.db.repositories.render_specs import (
    get_render_spec,
    name_region_ids,
    upsert_render_spec,
)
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
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.project import Project
from frameflow.domain.render import (
    RenderSpec,
    RenderSpecValue,
    carry_user_ownership,
    normalize_subtitle_box_masks,
)
from frameflow.domain.segment import Segment
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.errors import NotFound, ValidationFailed
from frameflow.jobs.batch_status import refresh_batch_status
from frameflow.media.extraction.cover import apply_cover_scope, source_keyframes
from frameflow.services.ai_voice import carry_ai_voice_forward
from frameflow.services.editor.commands import CommandResult, apply_segment_commands
from frameflow.services.editor.invalidation import plan_invalidations
from frameflow.services.editor.state import load_editor_state


def _add_it_again(what: str) -> str:
    return f"{what} is no longer in this video. Add it again from the library."


def validate_render_spec_assets(
    conn: sqlite3.Connection, *, project_id: str, spec: RenderSpecValue
) -> None:
    errors: dict[str, list[str]] = {}
    # A copy made for a library watermark or style can be cleaned up while a draft still names
    # it. The row is then gone: say which watermark or font it was, so the user can add it again.
    missing: list[str] = []

    def gone(key: str, what: str) -> None:
        message = _add_it_again(what)
        errors[key] = [message]
        missing.append(message)

    for field, overlays in (("masks", spec.masks), ("watermarks", spec.watermarks)):
        if len({v.id for v in overlays}) != len(overlays):
            errors[f"render_spec.{field}"] = ["Duplicate overlay id"]
    for i, w in enumerate(spec.watermarks):
        name = f"Watermark {i + 1}"
        if w.font_artifact_id is not None:
            font = get_artifact_for_project(conn, w.font_artifact_id, project_id)
            if font is None:
                gone(f"render_spec.watermarks[{i}].font_artifact_id", f"The font of {name}")
            elif font.kind != ArtifactKind.font or font.status != ArtifactStatus.ready:
                errors[f"render_spec.watermarks[{i}].font_artifact_id"] = [
                    "Font artifact is missing or not ready"
                ]
        if w.kind != "image" or w.image_artifact_id is None:
            continue
        a = get_artifact_for_project(conn, w.image_artifact_id, project_id)
        if a is None:
            gone(f"render_spec.watermarks[{i}].image_artifact_id", f"The image of {name}")
        elif a.kind != ArtifactKind.watermark or a.status != ArtifactStatus.ready:
            errors[f"render_spec.watermarks[{i}].image_artifact_id"] = [
                "Watermark artifact is missing or not ready"
            ]
    fid = spec.subtitle_style.font_artifact_id
    if fid:
        a = get_artifact_for_project(conn, fid, project_id)
        if a is None:
            gone("render_spec.subtitle_style.font_artifact_id", "The subtitle style font")
        elif a.kind != ArtifactKind.font or a.status != ArtifactStatus.ready:
            errors["render_spec.subtitle_style.font_artifact_id"] = [
                "Font artifact is missing or not ready"
            ]
    if spec.audio.music_artifact_id is not None:
        a = get_artifact_for_project(conn, spec.audio.music_artifact_id, project_id)
        if a is None or a.kind != ArtifactKind.music or a.status != ArtifactStatus.ready:
            errors["render_spec.audio.music_artifact_id"] = [
                "Music artifact is missing or not ready"
            ]
    if errors:
        raise ValidationFailed(
            " ".join(missing) if missing else "Invalid render assets", field_errors=errors
        )


def _frozen_references(conn: sqlite3.Connection, project_id: str) -> set[tuple[str, str, str]]:
    """(artifact_id, sha256, transcript) triples frozen by batch intake in this project."""
    known: set[tuple[str, str, str]] = set()
    rows = [
        r[0]
        for r in conn.execute(
            "SELECT localization_settings_json FROM source_videos WHERE project_id=? "
            "AND localization_settings_json IS NOT NULL",
            (project_id,),
        )
    ] + [
        r[0]
        for r in conn.execute(
            "SELECT applied_preset_json FROM batches WHERE project_id=? "
            "AND applied_preset_json IS NOT NULL",
            (project_id,),
        )
    ]
    for raw in rows:
        voice = json.loads(raw).get("voice") or {}
        triple = (
            voice.get("reference_artifact_id"),
            voice.get("reference_sha256"),
            voice.get("reference_text"),
        )
        if all(isinstance(v, str) for v in triple):
            known.add(triple)  # type: ignore[arg-type]
    return known


def validate_voice_reference(
    conn: sqlite3.Connection, *, project_id: str, settings: LocalizationSettings
) -> None:
    """An edited voice may only name a project reference copy with its frozen hash and text."""
    voice = settings.voice
    errors: dict[str, list[str]] = {}
    if voice.reference_asset_id is not None:
        errors["localization_settings.voice.reference_asset_id"] = [
            "Sources use the project copy made at batch intake"
        ]
    if voice.reference_artifact_id is not None:
        a = get_artifact_for_project(conn, voice.reference_artifact_id, project_id)
        if (
            a is None
            or a.kind != ArtifactKind.voice_reference
            or a.status != ArtifactStatus.ready
            or a.sha256 != voice.reference_sha256
        ):
            errors["localization_settings.voice.reference_artifact_id"] = [
                "Reference voice is missing, not ready or changed"
            ]
        elif (
            voice.reference_artifact_id,
            voice.reference_sha256,
            voice.reference_text,
        ) not in _frozen_references(conn, project_id):
            errors["localization_settings.voice.reference_text"] = [
                "The transcript does not match the frozen reference voice"
            ]
    if errors:
        raise ValidationFailed("Invalid reference voice", field_errors=errors)


def persist_segment_changes(
    tx: Transaction,
    source: SourceVideo,
    active: list[Segment],
    result: CommandResult,
    *,
    new_settings: LocalizationSettings | None = None,
    mark_user_edits: bool = True,
) -> None:
    # A character name card is shown translated, never spoken: refuse turning its voice on.
    names = name_region_ids(tx.conn, source.id)
    new_ids = {r.id for r in result.created}
    voiced_names = [
        r.id for r in result.segments
        if r.voice_enabled and r.region_id in names
        and (r.id in new_ids or r.id in result.voice_enabled_changed)
    ]
    if voiced_names:
        raise ValidationFailed(
            "Character name captions are never voiced",
            field_errors={
                f"segments[{sid}].voice_enabled": ["Character names are never voiced"]
                for sid in voiced_names[:20]
            },
        )
    plan = plan_invalidations(
        active,
        result,
        old_settings=source.localization_settings,
        new_settings=new_settings,
    )
    if result.tombstoned_ids and mark_user_edits:
        for row in active:
            if row.id in result.tombstoned_ids:
                update_segment(
                    tx,
                    row.model_copy(update={"user_edited_at": row.user_edited_at or tx.now_iso}),
                )
    if result.tombstoned_ids:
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
                    "translation_status": plan.translation_status.get(r.id, r.translation_status)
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


def _lines_kept(
    active: list[Segment], commands: Sequence[SegmentCommand], result: CommandResult
) -> dict[str, list[str]] | None:
    """The lines each new line was merged from, when this save left what is said unchanged; else None.

    Besides an untouched list (an empty map), that is a merge of repeats: neighbours with one
    translation become one line with that translation over the same time. Any other subtitle
    created, removed, retimed, rewritten or with its voice toggled returns None.
    """
    before = {s.id: s for s in active}
    for row in result.updated:
        old = before.get(row.id)
        if old is None or (old.content_hash, old.voice_enabled) != (
            row.content_hash,
            row.voice_enabled,
        ):
            return None
    parents: dict[str, list[str]] = {}
    for command in commands:
        if isinstance(command, MergeCommand):
            # A draft line that was itself merged stands for the lines it came from.
            parents[command.draft_id] = [
                origin for ref in command.ids for origin in parents.get(ref, [ref])
            ]
    created = {row.id: row for row in result.created}
    merged: dict[str, list[str]] = {}
    for draft_id, row_id in result.id_map.items():
        line_now = created.get(row_id)
        lines = [before.get(origin) for origin in parents.get(draft_id, [])]
        found = [line for line in lines if line is not None]
        if line_now is None or not found or len(found) != len(lines):
            return None
        said = (line_now.translated_text or "").strip()
        if (
            not said
            or any((line.translated_text or "").strip() != said for line in found)
            or any(line.voice_enabled != line_now.voice_enabled for line in found)
            or line_now.start_ms != min(line.start_ms for line in found)
            or line_now.end_ms != max(line.end_ms for line in found)
        ):
            return None
        merged[row_id] = [line.id for line in found]
    if len(merged) != len(created):
        return None
    consumed = {origin for origins in merged.values() for origin in origins}
    return merged if consumed == set(result.tombstoned_ids) else None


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
        old_spec = get_render_spec(tx.conn, source.id)
        # Plan B: the subtitle box keeps its linked blur mask whatever the editor sent. What the
        # user changed in the style or the box is theirs from now on: an AI run keeps it.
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
        validate_render_spec_assets(tx.conn, project_id=project.id, spec=render_spec)
        if (
            request.localization_settings is not None
            and request.localization_settings != source.localization_settings
        ):
            validate_voice_reference(
                tx.conn, project_id=project.id, settings=request.localization_settings
            )
        persist_segment_changes(
            tx, source, active, result, new_settings=request.localization_settings
        )
        upsert_render_spec(
            tx,
            RenderSpec(
                id=old_spec.id if old_spec else new_id(),
                source_video_id=source.id,
                revision=new_revision,
                value=render_spec,
                updated_at=tx.now_iso,
            ),
        )
        settings_changed = (
            request.localization_settings is not None
            and request.localization_settings != source.localization_settings
        )
        if settings_changed and request.localization_settings is not None:
            set_localization_settings(tx, source.id, request.localization_settings)
        else:
            merged = _lines_kept(active, request.commands, result)
            if merged is not None:
                # Layout, masks, style, approvals or merged repeats: the AI's voice still says
                # every subtitle.
                carry_ai_voice_forward(
                    tx.conn,
                    source.id,
                    old_revision=source.editor_revision,
                    new_revision=new_revision,
                    merged=merged,
                )
        if source.batch_id and (
            result.review_status_changed or result.created or result.tombstoned_ids
        ):
            refresh_batch_status(tx, source.batch_id)
        state = load_editor_state(tx.conn, project=project, source_id=source.id)
    return EditorSaveResponse(state=state, id_map=result.id_map)
