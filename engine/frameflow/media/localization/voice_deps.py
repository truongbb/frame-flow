"""Which voice artifacts and assembled track are current for a source (DB only, no file I/O)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from frameflow.db.repositories.artifacts import get_artifact
from frameflow.db.repositories.localization import (
    find_ready_artifact,
    find_voice_artifact,
    get_effective_provider_config,
)
from frameflow.db.repositories.render_specs import voice_view
from frameflow.db.repositories.segments import list_active_segments
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.repositories.voice_tracks import get_voice_track
from frameflow.domain.artifact import Artifact, VoiceArtifact
from frameflow.domain.enums import ArtifactStatus, VoiceArtifactStatus
from frameflow.domain.localization import ProviderRole
from frameflow.domain.segment import Segment
from frameflow.domain.voice_engine import VoiceEngine, is_clone_provider
from frameflow.domain.voice_track import voice_track_config_hash
from frameflow.errors import NotFound
from frameflow.media.localization.fitting import borrow_limit_for, fit_key, raw_tts_key
from frameflow.media.localization.voice_engine import effective_localization_settings

RAW_STEP = "tts_raw"
FIT_STEP = "tts_fit"
TRACK_STEP = "voice_track"


@dataclass(frozen=True)
class VoiceDependencyReport:
    source_video_id: str
    voice_artifacts: dict[str, VoiceArtifact] = field(default_factory=dict)
    missing_segment_ids: list[str] = field(default_factory=list)
    overflow_segment_ids: list[str] = field(default_factory=list)
    voice_track: Artifact | None = None
    overflow_artifacts: dict[str, VoiceArtifact] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        return (
            not self.missing_segment_ids
            and not self.overflow_segment_ids
            and self.voice_track is not None
        )


def source_duration_ms(duration_ms: int | None, segments: list[Segment]) -> int:
    return max([duration_ms or 0, *(s.end_ms for s in segments)])


def check_voice_dependencies(
    conn: sqlite3.Connection, source_video_id: str, *, engine: VoiceEngine | None = None
) -> VoiceDependencyReport:
    source = get_source_video(conn, source_video_id)
    if source is None:
        raise NotFound("Source not found")
    active = (
        list_active_segments(conn, source.active_extraction_id)
        if source.active_extraction_id
        else []
    )
    # Character name cards are shown translated, never voiced.
    active = voice_view(conn, source.id, active)
    enabled = [s for s in active if s.voice_enabled]
    settings = effective_localization_settings(conn, source, engine=engine)
    config = (
        get_effective_provider_config(conn, settings.voice.provider, ProviderRole.tts)
        if settings
        else None
    )
    if settings is None or config is None:
        return VoiceDependencyReport(source.id, missing_segment_ids=[s.id for s in enabled])
    duration = source_duration_ms(source.duration_ms, active)
    voices: dict[str, VoiceArtifact] = {}
    missing: list[str] = []
    overflow: list[str] = []
    overflow_artifacts: dict[str, VoiceArtifact] = {}
    for i, seg in enumerate(active):
        if not seg.voice_enabled:
            continue
        if seg.translated_text is None:
            missing.append(seg.id)
            continue
        rk = raw_tts_key(text=seg.translated_text, config=config, voice=settings.voice)
        raw = find_ready_artifact(
            conn, source.project_id, producer_step=RAW_STEP, producer_config_hash=rk
        )
        if raw is None:
            missing.append(seg.id)
            continue
        nxt = active[i + 1].start_ms if i + 1 < len(active) else None
        fk = fit_key(
            raw_sha256=raw.sha256,
            start_ms=seg.start_ms,
            end_ms=seg.end_ms,
            borrow_limit_ms=borrow_limit_for(seg.end_ms, nxt, duration),
            options=settings.fitting,
        )
        va = find_voice_artifact(conn, segment_id=seg.id, input_hash=rk, config_hash=fk)
        if va is None or va.status == VoiceArtifactStatus.stale:
            missing.append(seg.id)
        elif va.status == VoiceArtifactStatus.failed:
            overflow.append(seg.id)
            overflow_artifacts[seg.id] = va
        else:
            voices[seg.id] = va
    track: Artifact | None = None
    if not missing and not overflow:
        ref = get_voice_track(conn, source.id)
        artifact = get_artifact(conn, ref.artifact_id) if (
            ref and not ref.stale and not (
                is_clone_provider(settings.voice.provider)
                and ref.voice_engine is not None
                and ref.voice_engine != settings.voice.provider
            )
        ) else None
        if (
            artifact is not None
            and artifact.status == ArtifactStatus.ready
            and artifact.producer_config_hash
            == voice_track_config_hash(active, list(voices.values()))
        ):
            track = artifact
    return VoiceDependencyReport(source.id, voices, missing, overflow, track, overflow_artifacts)
