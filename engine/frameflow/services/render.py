"""Immutable render snapshots and their render/preview jobs (M5 Task 4).

A snapshot freezes everything a render consumes (segments with their texts and timing,
the RenderSpec value and every pinned artifact). Queued and running renders read only
the snapshot, never the mutable editor rows. The job finds its snapshot through
``jobs.input_json`` (R3): ``{"snapshot_id": <id or None>, "purpose": "final" | "preview"}``.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.artifacts import get_artifact, insert_artifact, list_artifacts
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.render_specs import get_render_spec, voice_view
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.snapshots import insert_render_snapshot
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.db.repositories.voice_tracks import get_voice_track
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import (
    ArtifactKind,
    ArtifactStatus,
    JobKind,
    ReviewStatus,
    TranslationStatus,
)
from frameflow.domain.hashing import sha256_file, sha256_json
from frameflow.domain.job import Job
from frameflow.domain.project import Project
from frameflow.domain.render import (
    PinnedArtifact,
    RenderSnapshot,
    RenderSnapshotBody,
    SnapshotSegment,
)
from frameflow.domain.segment import Segment, validate_active_segments
from frameflow.domain.types import new_id
from frameflow.errors import (
    ArtifactMissing,
    DependenciesStale,
    FrameFlowError,
    NotFound,
    RevisionConflict,
    ValidationFailed,
)
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.media.extraction.cover import restore_caption_rects
from frameflow.media.localization.voice_deps import check_voice_dependencies
from frameflow.media.render import fonts as bundled_fonts
from frameflow.media.render.fonts import DEFAULT_FONT_FAMILY
from frameflow.security.paths import resolve_existing_project_file, resolve_project_path
from frameflow.services.ai_voice import current_ai_voice

RenderPurpose = Literal["final", "preview"]
BUNDLED_FONT_STEP = "bundled_font"
RENDER_INPUT_PURPOSES: tuple[RenderPurpose, ...] = ("final", "preview")
_RENDER_KINDS = (JobKind.render, JobKind.preview_render)


@dataclass(frozen=True)
class RenderJobInput:
    snapshot_id: str | None
    purpose: RenderPurpose


def get_render_job_input(conn: sqlite3.Connection, job_id: str) -> RenderJobInput | None:
    """The render input of a render/preview_render job; None for every other job kind."""
    job = get_job(conn, job_id)
    if job is None or job.kind not in _RENDER_KINDS:
        return None
    value = get_job_input(conn, job_id)
    if value is None:
        return None
    snapshot_id = value.get("snapshot_id")
    purpose = value.get("purpose")
    if (snapshot_id is not None and not isinstance(snapshot_id, str)) or purpose not in (
        "final",
        "preview",
    ):
        return None
    return RenderJobInput(snapshot_id=snapshot_id, purpose=purpose)


@dataclass(frozen=True)
class PreparedRenderInputs:
    # Every weight of the bundled family: libass picks the face a subtitle's weight needs.
    bundled_fonts: tuple[Artifact, ...]


def _bundled_font_key(family: str, sha256: str) -> str:
    return sha256_json({"bundled_font": family, "sha256": sha256})


def _usable_bundled_font(
    conn: sqlite3.Connection, project: Project, config_hash: str
) -> Artifact | None:
    for a in list_artifacts(conn, project.id, kind=ArtifactKind.font):
        if (
            a.producer_step != BUNDLED_FONT_STEP
            or a.producer_config_hash != config_hash
            or a.status != ArtifactStatus.ready
        ):
            continue
        try:
            path = resolve_existing_project_file(Path(project.root_path), a.path)
        except FrameFlowError:
            continue
        if path.stat().st_size == a.size_bytes:
            return a
    return None


def ensure_bundled_font_artifact(
    db: Database, project: Project, family: str = DEFAULT_FONT_FAMILY, weight: int = 400
) -> Artifact:
    """Copy one bundled face into the project once and register it (outside any transaction).

    ArtifactMissing when the bundled font is not shipped or does not match its pinned hash.
    """
    try:
        font = bundled_fonts.bundled_face(family, weight)
        source = bundled_fonts.verify_bundled_face(font)
    except (KeyError, FileNotFoundError, ValueError) as exc:
        raise ArtifactMissing("The bundled subtitle font is missing or damaged") from exc
    key = _bundled_font_key(family, font.sha256)
    existing = _usable_bundled_font(db.connection(), project, key)
    if existing is not None:
        return existing
    root = Path(project.root_path)
    artifact_id = new_id()
    rel = f"assets/fonts/bundled/{artifact_id}-{font.file_name}"
    target = resolve_project_path(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    shutil.copyfile(source, partial)
    if sha256_file(partial) != font.sha256:
        partial.unlink(missing_ok=True)
        raise ArtifactMissing("The bundled subtitle font is missing or damaged")
    os.replace(partial, target)
    with db.transaction() as tx:
        raced = _usable_bundled_font(tx.conn, project, key)
        if raced is not None:
            tx.after_commit(lambda: target.unlink(missing_ok=True))
            return raced
        return insert_artifact(
            tx,
            Artifact(
                id=artifact_id,
                project_id=project.id,
                source_video_id=None,
                kind=ArtifactKind.font,
                path=rel,
                sha256=font.sha256,
                size_bytes=target.stat().st_size,
                producer_step=BUNDLED_FONT_STEP,
                producer_config_hash=key,
                created_at=tx.now_iso,
            ),
        )


def ensure_bundled_font_artifacts(
    db: Database, project: Project, family: str = DEFAULT_FONT_FAMILY
) -> tuple[Artifact, ...]:
    """Every weight of the bundled family, copied into the project and registered."""
    faces = bundled_fonts.bundled_faces(family)
    if not faces:
        raise ArtifactMissing("The bundled subtitle font is missing or damaged")
    return tuple(ensure_bundled_font_artifact(db, project, family, f.weight) for f in faces)


def prepare_render_inputs(db: Database, project: Project) -> PreparedRenderInputs:
    """File work that must happen before the snapshot transaction."""
    return PreparedRenderInputs(bundled_fonts=ensure_bundled_font_artifacts(db, project))


def _ready_in_project(
    conn: sqlite3.Connection, artifact_id: str | None, project_id: str
) -> Artifact | None:
    if artifact_id is None:
        return None
    a = get_artifact(conn, artifact_id)
    if a is None or a.project_id != project_id or a.status != ArtifactStatus.ready:
        return None
    return a


def _source_artifact(
    conn: sqlite3.Connection, project_id: str, source_id: str, source_path: str | None
) -> Artifact | None:
    ready = [
        a
        for a in list_artifacts(
            conn, project_id, kind=ArtifactKind.source, source_video_id=source_id
        )
        if a.status == ArtifactStatus.ready
    ]
    if source_path is not None:
        for a in ready:
            if a.path == source_path:
                return a
        return None
    return max(ready, key=lambda a: (a.created_at, a.id)) if ready else None


def _invalid_segment_ids(segments: Sequence[Segment], duration_ms: int | None) -> list[str]:
    try:
        validate_active_segments(segments, duration_ms)
    except ValidationFailed as exc:
        ids: list[str] = []
        for key in exc.field_errors:
            if key.startswith("segments[") and "]" in key:
                try:
                    index = int(key[len("segments[") : key.index("]")])
                except ValueError:
                    continue
                if 0 <= index < len(segments) and segments[index].id not in ids:
                    ids.append(segments[index].id)
        return ids or [s.id for s in segments]
    return []


def _pin(a: Artifact) -> PinnedArtifact:
    return PinnedArtifact(artifact_id=a.id, sha256=a.sha256)


def build_snapshot_body(
    conn: sqlite3.Connection,
    *,
    project: Project,
    source_id: str,
    expected_editor_revision: int,
    voice_artifact_ids: Sequence[str] | None,
    prepared: PreparedRenderInputs,
    renderer: Mapping[str, str],
    ai_voice: tuple[Artifact, Sequence[Artifact]] | None = None,
) -> RenderSnapshotBody:
    """Read-only dependency check and snapshot body (RevisionConflict | DependenciesStale | NotFound)."""
    source = get_source_video_for_project(conn, source_id, project.id)
    if source is None:
        raise NotFound("Source not found")
    spec = get_render_spec(conn, source.id)
    if source.editor_revision != expected_editor_revision:
        raise RevisionConflict(
            current_revision=source.editor_revision,
            current_active_extraction_id=source.active_extraction_id,
        )
    affected: list[str] = []
    # Why: "voice" (missing/outdated voice), "separation", "font", "asset"; the rest is "other".
    causes: list[str] = []

    def stale(item: str, cause: str = "other") -> None:
        if item not in affected:
            affected.append(item)
        if cause not in causes:
            causes.append(cause)

    source_artifact = _source_artifact(conn, project.id, source.id, source.source_path)
    if source_artifact is None:
        stale(source.id)

    extraction = (
        get_extraction(conn, source.active_extraction_id) if source.active_extraction_id else None
    )
    segments: list[Segment] = []
    if extraction is None:
        stale("active_extraction")
    else:
        segments = voice_view(conn, source.id, list_active_segments(conn, extraction.id))
        for sid in _invalid_segment_ids(segments, source.duration_ms):
            stale(sid)
    regions = {r.id: r for r in spec.value.subtitle_regions} if spec is not None else {}
    voice_enabled = [
        s for s in segments
        if s.voice_enabled and (s.region_id is None or (regions.get(s.region_id) and regions[s.region_id].enabled and regions[s.region_id].voice))
    ]
    if (
        ai_voice is None
        and voice_artifact_ids is None
        and voice_enabled
        and not check_voice_dependencies(conn, source.id).ready
    ):
        # An Editor/chain render after an AI workflow uses its current voice track.
        current = current_ai_voice(conn, source=source, project_id=project.id)
        if current is not None and all(s.id in current.segment_ids for s in voice_enabled):
            ai_voice = (current.track, current.candidates)
    for seg in segments:
        if not (
            seg.translated_text and seg.translated_text.strip()
        ) or seg.translation_status not in (
            TranslationStatus.complete,
            TranslationStatus.context_stale,
        ):
            stale(seg.id)
        if (
            ai_voice is None
            and seg.voice_enabled
            and seg.review_status == ReviewStatus.needs_review
        ):
            stale(seg.id)

    report = check_voice_dependencies(conn, source.id)
    active_voice_ids = {s.id for s in voice_enabled}
    for sid in (
        [] if ai_voice is not None else [
            sid for sid in (*report.missing_segment_ids, *report.overflow_segment_ids)
            if sid in active_voice_ids
        ]
    ):
        stale(sid, "voice")
    pinned_voices: list[PinnedArtifact] = []
    voice_track: PinnedArtifact | None = None
    if ai_voice is not None:
        track, candidates = ai_voice
        for artifact in [track, *candidates]:
            if _ready_in_project(conn, artifact.id, project.id) is None:
                stale(artifact.id, "voice")
        voice_track = _pin(track)
        pinned_voices = [_pin(artifact) for artifact in candidates]
    elif voice_enabled:
        ref = get_voice_track(conn, source.id)
        saved_track = report.voice_track
        if (
            saved_track is None
            or ref is None
            or ref.stale
            or ref.artifact_id != saved_track.id
            or _ready_in_project(conn, saved_track.id, project.id) is None
        ):
            stale("voice_track", "voice")
        else:
            voice_track = _pin(saved_track)
        for seg_id, voice in report.voice_artifacts.items():
            if seg_id not in active_voice_ids:
                continue
            voice_artifact = _ready_in_project(conn, voice.artifact_id, project.id)
            if voice_artifact is None:
                stale(seg_id, "voice")
            else:
                pinned_voices.append(_pin(voice_artifact))
    if voice_artifact_ids is not None:
        current_ids = {v.id for v in report.voice_artifacts.values()}
        requested = set(voice_artifact_ids)
        for vid in sorted(requested ^ current_ids):
            stale(vid, "voice")

    assets: list[PinnedArtifact] = []
    separation: list[PinnedArtifact] = []
    if spec is None:
        stale("render_spec")
    else:
        value = spec.value
        referenced: list[str] = []
        if value.subtitle_style.font_artifact_id is not None:
            referenced.append(value.subtitle_style.font_artifact_id)
        referenced += [
            w.font_artifact_id for w in value.watermarks
            if w.enabled and w.kind == "text" and w.font_artifact_id is not None
        ]
        referenced += [
            w.image_artifact_id
            for w in value.watermarks
            if w.enabled and w.image_artifact_id is not None
        ]
        if value.audio.music_artifact_id is not None:
            referenced.append(value.audio.music_artifact_id)
        for aid in dict.fromkeys(referenced):
            asset = _ready_in_project(conn, aid, project.id)
            if asset is None:
                stale(aid, "asset")
            else:
                assets.append(_pin(asset))
        mode = str(value.audio.music_mode)
        if mode != "original":
            ids = source.separation_artifact_ids
            background = _ready_in_project(
                conn, ids.background_artifact_id if ids else None, project.id
            )
            vocals = _ready_in_project(conn, ids.vocals_artifact_id if ids else None, project.id)
            if background is None or (mode == "background_plus_vocals" and vocals is None):
                stale("separation", "separation")
            else:
                separation.append(_pin(background))
                if mode == "background_plus_vocals" and vocals is not None:
                    separation.append(_pin(vocals))
    for bundled in prepared.bundled_fonts:
        font = _ready_in_project(conn, bundled.id, project.id)
        if font is None:
            stale(bundled.id, "font")
        elif all(p.artifact_id != font.id for p in assets):
            assets.append(_pin(font))

    if affected:
        raise DependenciesStale(
            "Render dependencies are missing or stale",
            details={"affected_ids": affected, "causes": causes},
        )
    assert source_artifact is not None and extraction is not None and spec is not None
    return RenderSnapshotBody(
        project_id=project.id,
        source_video_id=source.id,
        source_artifact=_pin(source_artifact),
        extraction_id=extraction.id,
        extraction_config_revision=extraction.config_revision,
        editor_revision=source.editor_revision,
        segments=[
            SnapshotSegment(
                id=s.id,
                ordinal=s.ordinal,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                source_text=s.source_text,
                translated_text=s.translated_text,
                voice_enabled=s.voice_enabled,
                content_hash=s.content_hash,
                region_id=s.region_id,
            )
            for s in segments
        ],
        render_spec_revision=spec.revision,
        render_spec=restore_caption_rects(spec.value, extraction.confidence_summary),
        voice_artifacts=pinned_voices,
        voice_track=voice_track,
        assets=assets,
        separation=separation,
        renderer=dict(renderer),
    )


def create_render_snapshot_and_job(
    tx: Transaction,
    *,
    project: Project,
    source_id: str,
    expected_editor_revision: int,
    voice_artifact_ids: Sequence[str] | None,
    purpose: RenderPurpose,
    prepared: PreparedRenderInputs,
    renderer: Mapping[str, str],
) -> tuple[RenderSnapshot, Job]:
    """Dependency checks, snapshot insert, job creation, input and enqueue: one transaction."""
    if purpose not in RENDER_INPUT_PURPOSES:
        raise ValueError(f"Unknown render purpose {purpose!r}")
    body = build_snapshot_body(
        tx.conn,
        project=project,
        source_id=source_id,
        expected_editor_revision=expected_editor_revision,
        voice_artifact_ids=voice_artifact_ids,
        prepared=prepared,
        renderer=renderer,
    )
    snapshot = insert_render_snapshot(
        tx, project_id=project.id, source_video_id=source_id, body=body
    )
    job = create_job(
        tx,
        kind=JobKind.render if purpose == "final" else JobKind.preview_render,
        project_id=project.id,
        source_video_id=source_id,
        input_snapshot_hash=snapshot.canonical_sha256,
    )
    set_job_input(tx, job.id, {"snapshot_id": snapshot.id, "purpose": purpose})
    job = enqueue_job(tx, job.id)
    return snapshot, job
