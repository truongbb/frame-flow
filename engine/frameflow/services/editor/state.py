"""Read-side editor state and dependency derivation."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import PurePosixPath
from typing import Literal

from frameflow.api.schemas.editor import (
    AssetRef,
    DependencyStatus,
    EditorSegment,
    EditorState,
    ExtractionSummary,
    OutputState,
    SegmentVoiceState,
    VoiceTrackState,
)
from frameflow.db.repositories.artifacts import get_artifact, get_artifact_by_path, list_artifacts
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.render_specs import get_render_spec, is_voiced
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.snapshots import get_render_snapshot
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.db.repositories.voice import list_voice_artifacts
from frameflow.db.repositories.voice_tracks import get_voice_track
from frameflow.db.repositories.workflow import effective_voice_engine
from frameflow.domain.enums import (
    ArtifactKind,
    ArtifactStatus,
    JobKind,
    JobState,
    TranslationStatus,
)
from frameflow.domain.project import Project
from frameflow.domain.render import RenderSpecValue, default_render_spec_value
from frameflow.domain.segment import Segment
from frameflow.domain.source import SourceVideo
from frameflow.domain.voice_engine import is_clone_provider
from frameflow.errors import NotFound
from frameflow.media.extraction.cover import restore_caption_rects
from frameflow.media.localization.voice_deps import VoiceDependencyReport, check_voice_dependencies
from frameflow.services.ai_voice import CurrentAIVoice, current_ai_voice
from frameflow.services.render import get_render_job_input

_ASSET_KINDS: dict[str, Literal["watermark", "font", "music"]] = {
    ArtifactKind.watermark: "watermark",
    ArtifactKind.font: "font",
    ArtifactKind.music: "music",
}


def _output(conn: sqlite3.Connection, source: SourceVideo, kind: JobKind) -> OutputState:
    jobs = [j for j in list_jobs(conn, source_video_id=source.id) if j.kind == kind]
    if not jobs:
        return OutputState()
    rowids = {
        row[1]: row[0]
        for row in conn.execute(
            "SELECT rowid, id FROM jobs WHERE source_video_id=? AND kind=?", (source.id, kind.value)
        )
    }
    job = max(jobs, key=lambda j: (j.created_at, rowids.get(j.id, -1)))
    out = OutputState(job_id=job.id, job_state=job.state, artifact_id=job.output_artifact_id)
    if job.state != JobState.completed:
        return out
    inp = get_render_job_input(conn, job.id)
    if inp is None or inp.snapshot_id is None:
        return out
    snap = get_render_snapshot(conn, inp.snapshot_id)
    if snap is None:
        return out
    return out.model_copy(
        update={
            "state": "current" if snap.body.editor_revision == source.editor_revision else "stale",
            "snapshot_id": snap.id,
            "editor_revision": snap.body.editor_revision,
        }
    )


def compute_dependencies(
    conn: sqlite3.Connection,
    *,
    project: Project,
    source: SourceVideo,
    segments: Sequence[Segment],
    render_spec: RenderSpecValue,
    report: VoiceDependencyReport | None = None,
    ai_voice: CurrentAIVoice | None = None,
) -> DependencyStatus:
    report = report or check_voice_dependencies(conn, source.id)
    names = {r.id for r in render_spec.subtitle_regions if r.kind == "label"}
    if ai_voice is None and report.voice_track is None:
        ai_voice = current_ai_voice(conn, source=source, project_id=project.id)
    old_rows = {v.segment_id for v in list_voice_artifacts(conn, [s.id for s in segments])}
    stale_rows = old_rows.intersection(report.missing_segment_ids)
    pending = [s.id for s in segments if s.translation_status == TranslationStatus.pending]
    stale = [s.id for s in segments if s.translation_status == TranslationStatus.stale]
    context = [s.id for s in segments if s.translation_status == TranslationStatus.context_stale]
    failed = [s.id for s in segments if s.translation_status == TranslationStatus.failed]
    ref = get_voice_track(conn, source.id)
    if report.voice_track:
        track = VoiceTrackState(state="current", artifact_id=report.voice_track.id)
    elif ai_voice is not None:
        # The AI workflow's track supersedes per-segment legacy voices for this revision.
        track = VoiceTrackState(state="current", artifact_id=ai_voice.track.id)
        report = VoiceDependencyReport(
            source.id,
            missing_segment_ids=[
                s.id for s in segments if is_voiced(s, names) and s.id not in ai_voice.segment_ids
            ],
            voice_track=ai_voice.track,
        )
        stale_rows = set()
    else:
        track = VoiceTrackState(state="stale" if ref else "missing")
    # A current manual or AI track wins over historical tracks made by another engine.
    # When neither is current, inspect the newest saved track for the applicable plan.
    if (
        track.state != "current"
        and source.localization_settings is not None
        and is_clone_provider(source.localization_settings.voice.provider)
    ):
        saved = conn.execute(
            "SELECT voice_engine FROM ("
            "SELECT voice_engine, updated_at AS saved_at, 0 AS priority "
            "FROM source_voice_tracks WHERE source_video_id=? "
            "UNION ALL SELECT t.voice_engine, a.created_at AS saved_at, 1 AS priority "
            "FROM ai_voice_tracks t JOIN artifacts a ON a.id=t.artifact_id "
            "WHERE t.source_id=? AND t.editor_revision=? AND t.speech_revision=("
            "SELECT revision FROM ai_speech_plans WHERE source_id=? AND editor_revision=? "
            "ORDER BY revision DESC LIMIT 1)) ORDER BY saved_at DESC, priority DESC LIMIT 1",
            (source.id, source.id, source.editor_revision, source.id, source.editor_revision),
        ).fetchone()
        changed = bool(
            saved and saved[0] is not None and saved[0] != effective_voice_engine(conn, source.id)
        )
        if changed:
            track = track.model_copy(update={"engine_changed": True, "state": "stale"})
    media = any(
        a is not None and a.status == ArtifactStatus.ready
        for a in (
            get_artifact_by_path(conn, project.id, source.source_path)
            if source.source_path
            else None,
            get_artifact_by_path(conn, project.id, source.proxy_path)
            if source.proxy_path
            else None,
        )
    )
    stems = source.separation_artifact_ids
    ready_stems = bool(stems) and all(
        (a := get_artifact(conn, i)) is not None
        and a.project_id == project.id
        and a.status == ArtifactStatus.ready
        for i in (
            [
                stems.background_artifact_id,
                *([stems.vocals_artifact_id] if stems.vocals_artifact_id else []),
            ]
            if stems
            else []
        )
    )
    sep: Literal["not_needed", "ready", "missing"] = (
        "not_needed"
        if render_spec.audio.music_mode == "original"
        else ("ready" if ready_stems else "missing")
    )
    return DependencyStatus(
        media="ready" if media else "missing",
        translation_pending=pending,
        translation_stale=stale,
        translation_context_stale=context,
        translation_failed=failed,
        voice_missing=[i for i in report.missing_segment_ids if i not in stale_rows],
        voice_stale=sorted(stale_rows),
        voice_failed=report.overflow_segment_ids,
        needs_review=[s.id for s in segments if s.review_status == "needs_review"],
        voice_track=track,
        separation=sep,
        render=_output(conn, source, JobKind.render),
        preview_render=_output(conn, source, JobKind.preview_render),
    )


def load_editor_state(conn: sqlite3.Connection, *, project: Project, source_id: str) -> EditorState:
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    segs = (
        list_active_segments(conn, source.active_extraction_id)
        if source.active_extraction_id
        else []
    )
    spec_row = get_render_spec(conn, source.id)
    spec = spec_row.value if spec_row else default_render_spec_value()
    report = check_voice_dependencies(conn, source.id)
    ai_voice = (
        current_ai_voice(conn, source=source, project_id=project.id)
        if report.voice_track is None
        else None
    )
    voices = report.voice_artifacts
    rows = []
    names = {r.id for r in spec.subtitle_regions if r.kind == "label"}
    for s in segs:
        if not is_voiced(s, names):
            vs = SegmentVoiceState(state="disabled")
        elif ai_voice is not None:
            # Voiced by the AI track (possibly merged with neighbours into one utterance).
            candidate = ai_voice.segment_artifacts.get(s.id)
            vs = SegmentVoiceState(
                state="ready" if candidate is not None else "missing",
                artifact_id=candidate.id if candidate is not None else None,
            )
        elif s.id in voices:
            v = voices[s.id]
            a = get_artifact(conn, v.artifact_id)
            vs = SegmentVoiceState(
                state="ready",
                voice_artifact_id=v.id,
                artifact_id=a.id if a else None,
                duration_ms=v.duration_ms,
            )
        elif s.id in report.overflow_segment_ids:
            failed_voice = report.overflow_artifacts.get(s.id)
            a = get_artifact(conn, failed_voice.artifact_id) if failed_voice else None
            vs = SegmentVoiceState(
                state="failed",
                voice_artifact_id=failed_voice.id if failed_voice else None,
                artifact_id=a.id
                if a and a.project_id == project.id and a.status == ArtifactStatus.ready
                else None,
                duration_ms=failed_voice.duration_ms if failed_voice else None,
            )
        elif s.id in report.missing_segment_ids:
            vs = SegmentVoiceState(
                state="stale" if list_voice_artifacts(conn, [s.id]) else "missing"
            )
        else:
            vs = SegmentVoiceState(state="missing")
        rows.append(
            EditorSegment(
                id=s.id,
                ordinal=s.ordinal,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                source_text=s.source_text,
                translated_text=s.translated_text,
                source_confidence=s.source_confidence,
                translation_status=s.translation_status,
                review_status=s.review_status,
                voice_enabled=s.voice_enabled,
                region_id=s.region_id,
                content_hash=s.content_hash,
                voice=vs,
            )
        )
    extraction = (
        get_extraction(conn, source.active_extraction_id) if source.active_extraction_id else None
    )
    if extraction is not None:
        spec = restore_caption_rects(spec, extraction.confidence_summary)
    assets = [
        AssetRef(
            artifact_id=a.id,
            kind=_ASSET_KINDS[a.kind],
            sha256=a.sha256,
            size_bytes=a.size_bytes,
            file_name=PurePosixPath(a.path).name,
            created_at=a.created_at,
        )
        for a in list_artifacts(conn, project.id)
        if a.kind in _ASSET_KINDS and a.status == ArtifactStatus.ready
    ]
    return EditorState(
        source_id=source.id,
        project_id=source.project_id,
        editor_revision=source.editor_revision,
        active_extraction_id=source.active_extraction_id,
        extraction=ExtractionSummary(
            id=extraction.id, mode=extraction.mode, status=extraction.status
        )
        if extraction
        else None,
        duration_ms=source.duration_ms,
        width=source.width,
        height=source.height,
        frame_rate=source.frame_rate,
        segments=rows,
        render_spec=spec,
        render_spec_revision=spec_row.revision if spec_row else None,
        localization_settings=source.localization_settings,
        dependencies=compute_dependencies(
            conn,
            project=project,
            source=source,
            segments=segs,
            render_spec=spec,
            report=report,
            ai_voice=ai_voice,
        ),
        assets=assets,
    )
