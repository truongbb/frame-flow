"""Enqueue translate/tts jobs for the API (validation rules of M4 Task 11)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from frameflow.api.schemas.localization import (
    LocalizationJobCreated,
    TranslateRequest,
    VoiceRequest,
)
from frameflow.db.repositories.artifacts import get_artifact_for_project
from frameflow.db.repositories.localization import (
    effective_provider_id,
    get_provider_config,
    list_unresolved_requests_for_source,
)
from frameflow.db.repositories.provider_requests import acknowledge_provider_requests
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.domain.enums import ArtifactKind, ArtifactStatus, JobKind, TranslationStatus
from frameflow.domain.localization import ProviderRole, SegmentRef, effective_model
from frameflow.domain.project import Project
from frameflow.domain.segment import Segment
from frameflow.domain.source import SourceVideo
from frameflow.errors import (
    AcknowledgementRequired,
    DependenciesStale,
    NotFound,
    RevisionConflict,
    ValidationFailed,
)
from frameflow.jobs.service import enqueue_job
from frameflow.media.localization.jobs import create_translate_job, create_tts_job
from frameflow.media.localization.voice_engine import effective_localization_settings
from frameflow.providers.errors import ProviderNotConfigured
from frameflow.providers.runtime import adapter_spec_for, read_provider_key, require_available

if TYPE_CHECKING:
    import sqlite3

    from frameflow.api.context import AppContext


def _source(conn: sqlite3.Connection, source_id: str, project: Project) -> SourceVideo:
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    return source


def _check_provider(
    conn: sqlite3.Connection, source: SourceVideo, role: ProviderRole, *, require_key: bool
) -> None:
    settings = effective_localization_settings(conn, source)
    if settings is None:
        raise ProviderNotConfigured(provider_id="", reason="no_settings")
    stored = (
        settings.translation_profile.provider
        if role == ProviderRole.translation
        else settings.voice.provider
    )
    provider_id = effective_provider_id(conn, stored, role)
    config = get_provider_config(conn, provider_id)
    if config is None:
        raise ProviderNotConfigured(provider_id=provider_id, reason="unknown_provider")
    spec = adapter_spec_for(config, role)
    if not require_key:
        return  # refit-only: no provider call can happen
    if spec.capabilities.requires_reference and role == ProviderRole.tts:
        _check_reference(conn, source)
    if not spec.capabilities.requires_key:
        # Keyless local adapters (R2-2): readiness instead of a keychain entry.
        selected_model = (
            settings.translation_profile.model
            if role == ProviderRole.translation
            else settings.voice.model
        )
        require_available(spec, config, model=effective_model(selected_model, config.model))
    elif read_provider_key(provider_id) is None:
        raise ProviderNotConfigured(provider_id=provider_id, reason="key_missing")


def _check_reference(conn: sqlite3.Connection, source: SourceVideo) -> None:
    """Voice cloning needs the source's frozen project reference voice (not the library)."""
    assert source.localization_settings is not None
    voice = source.localization_settings.voice
    artifact = (
        get_artifact_for_project(conn, voice.reference_artifact_id, source.project_id)
        if voice.reference_artifact_id
        else None
    )
    if (
        artifact is None
        or artifact.kind != ArtifactKind.voice_reference
        or artifact.status != ArtifactStatus.ready
        or artifact.sha256 != voice.reference_sha256
    ):
        raise ValidationFailed(
            "This voice needs a reference voice",
            field_errors={
                "localization_settings.voice.reference_artifact_id": [
                    "Add a reference voice and transcript to the preset, then create the batch"
                ]
            },
        )


def _check_common(
    conn: sqlite3.Connection,
    source: SourceVideo,
    expected_revision: int,
    role: ProviderRole,
    *,
    require_key: bool = True,
) -> list[Segment]:
    if source.editor_revision != expected_revision:
        raise RevisionConflict(
            current_revision=source.editor_revision,
            current_active_extraction_id=source.active_extraction_id,
        )
    if source.active_extraction_id is None:
        raise DependenciesStale(
            "The source has no active segments", details={"affected_ids": [source.id]}
        )
    _check_provider(conn, source, role, require_key=require_key)
    return list_active_segments(conn, source.active_extraction_id)


def _select(active: list[Segment], ids: list[str]) -> list[Segment]:
    by_id = {s.id: s for s in active}
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        raise ValidationFailed(
            "Segments are not active", field_errors={"segment_ids": ["Not an active segment"]}
        )
    return [by_id[i] for i in dict.fromkeys(ids)]


def _create(
    ctx: AppContext,
    source: SourceVideo,
    kind: Literal["translate", "tts"],
    selected: list[Segment] | None,
    acknowledge: bool,
) -> LocalizationJobCreated:
    refs = (
        None
        if selected is None
        else [SegmentRef(segment_id=s.id, content_hash=s.content_hash) for s in selected]
    )
    with ctx.db.transaction() as tx:
        current = get_source_video_for_project(tx.conn, source.id, source.project_id)
        if current is None or current.editor_revision != source.editor_revision:
            raise RevisionConflict(
                current_revision=current.editor_revision if current else source.editor_revision,
                current_active_extraction_id=current.active_extraction_id if current else None,
            )
        unresolved = list_unresolved_requests_for_source(tx.conn, source.id, JobKind(kind))
        if unresolved and not acknowledge:
            raise AcknowledgementRequired(
                "An earlier provider request may already have been charged",
                details={"provider_request_ids": [p.id for p in unresolved]},
            )
        if unresolved:
            acknowledge_provider_requests(tx, [p.id for p in unresolved])
        create = create_translate_job if kind == "translate" else create_tts_job
        job = create(tx, source=current, segment_refs=refs)
        enqueue_job(tx, job.id)
    return LocalizationJobCreated(
        job_id=job.id, segment_ids=[s.id for s in selected] if selected is not None else []
    )


def request_translation(
    ctx: AppContext, project: Project, source_id: str, body: TranslateRequest
) -> LocalizationJobCreated:
    conn = ctx.db.connection()
    source = _source(conn, source_id, project)
    active = _check_common(conn, source, body.expected_editor_revision, ProviderRole.translation)
    if (body.segment_ids is None) == (body.scope is None):
        raise ValidationFailed(
            "Give either segment_ids or scope",
            field_errors={
                "segment_ids": ["Exactly one of segment_ids or scope is required"],
                "scope": ["Exactly one of segment_ids or scope is required"],
            },
        )
    if body.segment_ids is not None:
        selected = _select(active, list(body.segment_ids))
        if not selected:
            raise ValidationFailed(
                "No segments selected", field_errors={"segment_ids": ["Select a segment"]}
            )
    else:
        selected = [
            s
            for s in active
            if s.translation_status
            in (TranslationStatus.pending, TranslationStatus.stale, TranslationStatus.context_stale)
        ]
        if not selected:
            raise ValidationFailed(
                "Nothing needs translation", field_errors={"scope": ["No stale segments"]}
            )
    return _create(ctx, source, "translate", selected, body.acknowledge_possible_charge)


def request_voice(
    ctx: AppContext, project: Project, source_id: str, body: VoiceRequest
) -> LocalizationJobCreated:
    conn = ctx.db.connection()
    source = _source(conn, source_id, project)
    # segment_ids=[] is refit/reassemble from cached audio only: no provider call, no key.
    active = _check_common(
        conn,
        source,
        body.expected_editor_revision,
        ProviderRole.tts,
        require_key=bool(body.segment_ids),
    )
    selected = _select(active, list(body.segment_ids))
    return _create(ctx, source, "tts", selected, body.acknowledge_possible_charge)
