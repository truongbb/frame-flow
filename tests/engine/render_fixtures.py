"""M5 render test data: a fully render-ready source built through the owners' key functions.

Voices and the assembled voice track are registered with M4's ``raw_tts_key`` / ``fit_key`` /
``voice_track_config_hash`` and recorded with M4's ``record_voice_track``, so M4's
``check_voice_dependencies`` reports the source ready without running any provider.
"""

from __future__ import annotations

import io
import sys
import wave
from dataclasses import dataclass
from pathlib import Path

from frameflow.db.connection import Database
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.extractions import insert_extraction
from frameflow.db.repositories.localization import get_provider_config, replace_provider_configs
from frameflow.db.repositories.render_specs import upsert_render_spec
from frameflow.db.repositories.segments import insert_segments, list_active_segments
from frameflow.db.repositories.sources import (
    get_source_video,
    insert_source_video,
    set_active_extraction,
    set_localization_settings,
)
from frameflow.db.repositories.voice import insert_voice_artifact, set_voice_artifact_status
from frameflow.db.repositories.voice_tracks import record_voice_track
from frameflow.domain.artifact import Artifact, VoiceArtifact
from frameflow.domain.extraction import Extraction
from frameflow.domain.hashing import sha256_bytes, sha256_json
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.preset import (
    FittingOptions,
    LocalizationSettings,
    TranslationProfile,
    VoiceSettings,
)
from frameflow.domain.project import Project
from frameflow.domain.render import RenderSpec, RenderSpecValue, default_render_spec_value
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.domain.voice_track import voice_track_config_hash
from frameflow.media.localization.fitting import (
    borrow_limit_for,
    fit_key,
    plan_fit,
    raw_tts_key,
)
from frameflow.media.localization.voice_deps import FIT_STEP, RAW_STEP, TRACK_STEP

TTS_PROVIDER = "tts-render-test"
LLM_PROVIDER = "llm-render-test"
DEFAULT_CUES = (
    (0, 1500, "你好", "Xin chào"),
    (2000, 3500, "再见", "Tạm biệt"),
)

_FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Geneva.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
)


def find_test_font() -> Path | None:
    """A TrueType font already installed on this machine (stand-in for the unshipped Noto Sans)."""
    for candidate in _FONT_CANDIDATES:
        p = Path(candidate)
        if p.is_file():
            return p
    roots = [Path("/System/Library/Fonts"), Path("/usr/share/fonts")]
    if sys.platform == "win32":
        roots = [Path("C:/Windows/Fonts")]
    for root in roots:
        if root.is_dir():
            for p in sorted(root.rglob("*.ttf")):
                return p
    return None


def wav_bytes(ms: int, *, value: int = 1000, rate: int = 48000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(int(value).to_bytes(2, "little", signed=True) * (ms * rate // 1000))
    return buf.getvalue()


@dataclass(frozen=True)
class RenderReadySource:
    source: SourceVideo
    segments: list[Segment]
    voice_artifacts: list[VoiceArtifact]
    voice_track: Artifact | None
    spec: RenderSpec
    source_artifact: Artifact


def _settings() -> LocalizationSettings:
    return LocalizationSettings(
        voice=VoiceSettings(provider=TTS_PROVIDER, model="default", voice_id="vi-test-1"),
        translation_profile=TranslationProfile(provider=LLM_PROVIDER, model="m1"),
        fitting=FittingOptions(),
    )


def ensure_provider_configs(db: Database) -> None:
    with db.transaction() as tx:
        if get_provider_config(tx.conn, TTS_PROVIDER) is None:
            replace_provider_configs(
                tx,
                [
                    ProviderConfig(
                        provider_id=LLM_PROVIDER,
                        role="translation",
                        adapter="fake_llm",
                        model="m1",
                        updated_at=tx.now_iso,
                    ),
                    ProviderConfig(
                        provider_id=TTS_PROVIDER,
                        role="tts",
                        adapter="fake_tts",
                        model=None,
                        updated_at=tx.now_iso,
                    ),
                ],
            )


def _write(project: Project, rel: str, data: bytes) -> None:
    p = Path(project.root_path).joinpath(*rel.split("/"))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def _artifact(tx, project, source_id, *, kind, rel, data, step, key) -> Artifact:
    _write(project, rel, data)
    return insert_artifact(
        tx,
        Artifact(
            id=new_id(),
            project_id=project.id,
            source_video_id=source_id,
            kind=kind,
            path=rel,
            sha256=sha256_bytes(data),
            size_bytes=len(data),
            producer_step=step,
            producer_config_hash=key,
            created_at=tx.now_iso,
        ),
    )


def build_voices(
    db: Database, project: Project, source_id: str
) -> tuple[list[VoiceArtifact], Artifact | None]:
    """Register fitted voices for every voice-enabled active segment and record the track."""
    ensure_provider_configs(db)
    with db.transaction() as tx:
        source = get_source_video(tx.conn, source_id)
        assert source is not None and source.active_extraction_id is not None
        settings = source.localization_settings
        assert settings is not None
        config = get_provider_config(tx.conn, settings.voice.provider)
        assert config is not None
        active = list_active_segments(tx.conn, source.active_extraction_id)
        duration = max([source.duration_ms or 0, *(s.end_ms for s in active)])
        voices: list[VoiceArtifact] = []
        for i, seg in enumerate(active):
            if not seg.voice_enabled or seg.translated_text is None:
                continue
            raw_ms = max(100, (seg.end_ms - seg.start_ms) // 2)
            data = wav_bytes(raw_ms)
            rk = raw_tts_key(text=seg.translated_text, config=config, voice=settings.voice)
            raw = _artifact(
                tx,
                project,
                source.id,
                kind="voice",
                rel=f"voice/{source.id}/raw-{new_id()}.wav",
                data=data,
                step=RAW_STEP,
                key=rk,
            )
            nxt = active[i + 1].start_ms if i + 1 < len(active) else None
            limit = borrow_limit_for(seg.end_ms, nxt, duration)
            fk = fit_key(
                raw_sha256=raw.sha256,
                start_ms=seg.start_ms,
                end_ms=seg.end_ms,
                borrow_limit_ms=limit,
                options=settings.fitting,
            )
            plan = plan_fit(
                raw_ms=raw_ms,
                start_ms=seg.start_ms,
                end_ms=seg.end_ms,
                borrow_limit_ms=limit,
                options=settings.fitting,
            )
            fitted = _artifact(
                tx,
                project,
                source.id,
                kind="voice",
                rel=f"voice/{source.id}/fit-{new_id()}.wav",
                data=wav_bytes(seg.end_ms - seg.start_ms),
                step=FIT_STEP,
                key=fk,
            )
            voices.append(
                insert_voice_artifact(
                    tx,
                    VoiceArtifact(
                        id=new_id(),
                        segment_id=seg.id,
                        artifact_id=fitted.id,
                        provider=config.provider_id,
                        model="default",
                        voice=settings.voice.voice_id,
                        input_hash=rk,
                        config_hash=fk,
                        path=fitted.path,
                        duration_ms=seg.end_ms - seg.start_ms,
                        status="ready",
                        created_at=tx.now_iso,
                        fit=plan.as_dict(),
                    ),
                )
            )
        track = None
        if voices:
            track = _artifact(
                tx,
                project,
                source.id,
                kind="voice_track",
                rel=f"voice/{source.id}/track-{new_id()}.wav",
                data=wav_bytes(duration, value=500),
                step=TRACK_STEP,
                key=voice_track_config_hash(active, voices),
            )
            record_voice_track(tx, source.id, track.id)
    return voices, track


def stale_voice(db: Database, voice: VoiceArtifact) -> None:
    with db.transaction() as tx:
        set_voice_artifact_status(tx, [voice.id], "stale")


def build_render_ready_source(
    db: Database,
    project: Project,
    media: bytes,
    *,
    duration_ms: int = 4000,
    cues=DEFAULT_CUES,
    spec_value: RenderSpecValue | None = None,
    ext: str = "mp4",
    with_voices: bool = True,
    batch_id: str | None = None,
) -> RenderReadySource:
    source_id = new_id()
    rel = f"sources/{source_id}/source.{ext}"
    ensure_provider_configs(db)
    with db.transaction() as tx:
        source = insert_source_video(
            tx,
            SourceVideo(
                id=source_id,
                project_id=project.id,
                batch_id=batch_id,
                platform="local",
                source_ref=f"synthetic-{source_id}",
                source_path=rel,
                duration_ms=duration_ms,
                source_status="downloaded",
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )
        source_artifact = _artifact(
            tx,
            project,
            source.id,
            kind="source",
            rel=rel,
            data=media,
            step="download",
            key=sha256_json({"source": source.id}),
        )
        result = _artifact(
            tx,
            project,
            source.id,
            kind="extraction",
            rel=f"extractions/{source.id}/result.json",
            data=b"{}",
            step="extract",
            key=sha256_json({"extract": source.id}),
        )
        extraction = insert_extraction(
            tx,
            Extraction(
                id=new_id(),
                source_video_id=source.id,
                mode="embedded",
                config_revision=1,
                status="complete",
                result_artifact_id=result.id,
                created_at=tx.now_iso,
            ),
        )
        set_active_extraction(tx, source.id, extraction.id)
        set_localization_settings(tx, source.id, _settings())
        segments = [
            Segment(
                id=new_id(),
                extraction_id=extraction.id,
                source_video_id=source.id,
                ordinal=i,
                start_ms=start,
                end_ms=end,
                source_text=src_text,
                translated_text=vi,
                translation_status="complete",
                content_hash=segment_content_hash(src_text, vi, start, end, True),
                updated_at=tx.now_iso,
            )
            for i, (start, end, src_text, vi) in enumerate(cues)
        ]
        insert_segments(tx, segments)
        current = get_source_video(tx.conn, source.id)
        assert current is not None
        spec = upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(),
                source_video_id=source.id,
                revision=current.editor_revision,
                value=spec_value or default_render_spec_value(),
                updated_at=tx.now_iso,
            ),
        )
    voices, track = build_voices(db, project, source_id) if with_voices else ([], None)
    source = get_source_video(db.connection(), source_id)
    assert source is not None
    return RenderReadySource(source, segments, voices, track, spec, source_artifact)


RENDERER = {"renderer_version": "1", "ffmpeg_version": "7.1"}
