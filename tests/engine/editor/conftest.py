"""M7 editor fixtures, built on the M1/M2 fixtures in tests/engine/conftest.py.

Deferred (needs M5 Tasks 4+): `completed_render_job`, which links a render snapshot to a job
through M5's `get_render_job_input`. It is added together with M7 Task 4.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.extractions import insert_extraction
from frameflow.db.repositories.localization import get_provider_config, replace_provider_configs
from frameflow.db.repositories.segments import insert_segments, list_active_segments
from frameflow.db.repositories.sources import (
    get_source_video,
    insert_source_video,
    set_active_extraction,
    set_localization_settings,
)
from frameflow.db.repositories.voice import insert_voice_artifact
from frameflow.db.repositories.voice_tracks import record_voice_track
from frameflow.domain.artifact import Artifact, VoiceArtifact
from frameflow.domain.batch import Batch
from frameflow.domain.extraction import Extraction
from frameflow.domain.hashing import sha256_bytes, sha256_json
from frameflow.domain.localization import ProviderConfig, effective_model
from frameflow.domain.preset import (
    FittingOptions,
    LocalizationSettings,
    TranslationProfile,
    VoiceSettings,
)
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.source import SourceVideo
from frameflow.domain.types import new_id
from frameflow.domain.voice_track import voice_track_config_hash
from frameflow.media.localization.fitting import borrow_limit_for, fit_key, raw_tts_key
from frameflow.media.localization.voice_deps import (
    FIT_STEP,
    RAW_STEP,
    TRACK_STEP,
    check_voice_dependencies,
    source_duration_ms,
)

NOW = "2026-12-11T08:00:00.000Z"
EDITOR_LLM = "llm-editor"
EDITOR_TTS = "tts-editor"


def editor_localization_settings() -> LocalizationSettings:
    return LocalizationSettings(
        voice=VoiceSettings(provider=EDITOR_TTS, model="default", voice_id="vi-editor-1"),
        translation_profile=TranslationProfile(provider=EDITOR_LLM, model="m1", prompt_revision=1),
        fitting=FittingOptions(),
    )


def editor_provider_configs(now: str) -> list[ProviderConfig]:
    return [
        ProviderConfig(
            provider_id=EDITOR_LLM,
            role="translation",
            adapter="fake_llm",
            model="m1",
            updated_at=now,
        ),
        ProviderConfig(
            provider_id=EDITOR_TTS, role="tts", adapter="fake_tts", model=None, updated_at=now
        ),
    ]


def build_segment(**overrides: object) -> Segment:
    values: dict[str, object] = {
        "id": new_id(),
        "extraction_id": new_id(),
        "source_video_id": new_id(),
        "ordinal": 0,
        "start_ms": 0,
        "end_ms": 1000,
        "source_text": "A",
        "translated_text": "vi-A",
        "translation_status": "complete",
        "review_status": "untouched",
        "voice_enabled": True,
        "updated_at": NOW,
    }
    values.update(overrides)
    values["content_hash"] = segment_content_hash(
        str(values["source_text"]),
        values["translated_text"],  # type: ignore[arg-type]
        int(values["start_ms"]),  # type: ignore[call-overload]
        int(values["end_ms"]),  # type: ignore[call-overload]
        bool(values["voice_enabled"]),
    )
    return Segment.model_validate(values)


def build_pure_set(
    texts: Sequence[str] = ("A", "B", "C", "D", "E", "F", "G"),
    *,
    slot_ms: int = 1000,
    gap_ms: int = 0,
) -> list[Segment]:
    ext, src = new_id(), new_id()
    return [
        build_segment(
            extraction_id=ext,
            source_video_id=src,
            ordinal=i,
            start_ms=i * (slot_ms + gap_ms),
            end_ms=i * (slot_ms + gap_ms) + slot_ms,
            source_text=t,
            translated_text=f"vi-{t}",
        )
        for i, t in enumerate(texts)
    ]


@dataclass(frozen=True)
class ActiveSet:
    source: SourceVideo
    extraction_id: str
    segments: list[Segment]


def _write(project_root: str, rel_path: str, content: bytes) -> None:
    p = Path(project_root) / rel_path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)


@pytest.fixture
def make_segment():
    return build_segment


@pytest.fixture
def make_active_set(app_db, project):
    def make(
        texts: Sequence[str] = ("A", "B", "C", "D", "E", "F", "G"),
        *,
        slot_ms: int = 1000,
        gap_ms: int = 0,
        duration_ms: int = 60000,
        batch: Batch | None = None,
    ) -> ActiveSet:
        content = b'{"segments":[]}'
        with app_db.transaction() as tx:
            src = insert_source_video(
                tx,
                SourceVideo(
                    id=new_id(),
                    batch_id=batch.id if batch else None,
                    project_id=project.id,
                    platform="local",
                    source_ref="synthetic",
                    duration_ms=duration_ms,
                    width=1920,
                    height=1080,
                    frame_rate=30.0,
                    source_status="downloaded",
                    created_at=tx.now_iso,
                    updated_at=tx.now_iso,
                ),
            )
            set_localization_settings(tx, src.id, editor_localization_settings())
            rel = f"extractions/{src.id}/result.json"
            _write(project.root_path, rel, content)
            art = insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=project.id,
                    source_video_id=src.id,
                    kind="extraction",
                    path=rel,
                    sha256=sha256_bytes(content),
                    size_bytes=len(content),
                    producer_step="extract",
                    producer_config_hash=sha256_json({"source": src.id}),
                    created_at=tx.now_iso,
                ),
            )
            ext = insert_extraction(
                tx,
                Extraction(
                    id=new_id(),
                    source_video_id=src.id,
                    mode="embedded",
                    config_revision=1,
                    status="complete",
                    result_artifact_id=art.id,
                    created_at=tx.now_iso,
                ),
            )
            segments = [
                build_segment(
                    extraction_id=ext.id,
                    source_video_id=src.id,
                    ordinal=i,
                    start_ms=i * (slot_ms + gap_ms),
                    end_ms=i * (slot_ms + gap_ms) + slot_ms,
                    source_text=t,
                    translated_text=f"vi-{t}",
                    updated_at=tx.now_iso,
                )
                for i, t in enumerate(texts)
            ]
            insert_segments(tx, segments)
            cas_editor_revision(
                tx, src.id, expected_editor_revision=1, expected_active_extraction_id=None
            )
            set_active_extraction(tx, src.id, ext.id)
            # Tests start from revision 1 (plan Task 1, Step 3).
            tx.conn.execute("UPDATE source_videos SET editor_revision=1 WHERE id=?", (src.id,))
            src = get_source_video(tx.conn, src.id)
        return ActiveSet(source=src, extraction_id=ext.id, segments=segments)

    return make


def _ensure_provider_configs(tx) -> None:
    if get_provider_config(tx.conn, EDITOR_TTS) is None:
        replace_provider_configs(tx, editor_provider_configs(tx.now_iso))


@pytest.fixture
def make_voice(app_db, project):
    """A fitted VoiceArtifact whose raw/fit keys match the current M4 settings."""

    def make(segment: Segment, *, status: str = "ready") -> VoiceArtifact:
        assert segment.translated_text is not None, "a voice needs translated text"
        with app_db.transaction() as tx:
            _ensure_provider_configs(tx)
            src = get_source_video(tx.conn, segment.source_video_id)
            settings = src.localization_settings
            config = get_provider_config(tx.conn, settings.voice.provider)
            active = list_active_segments(tx.conn, segment.extraction_id)
            idx = next(i for i, s in enumerate(active) if s.id == segment.id)
            nxt = active[idx + 1].start_ms if idx + 1 < len(active) else None
            duration = source_duration_ms(src.duration_ms, active)
            rk = raw_tts_key(text=segment.translated_text, config=config, voice=settings.voice)
            raw_bytes = b"raw:" + segment.id.encode()
            raw_rel = f"voice/raw/{segment.id}.wav"
            _write(project.root_path, raw_rel, raw_bytes)
            raw = insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=project.id,
                    source_video_id=src.id,
                    kind="voice",
                    path=raw_rel,
                    sha256=sha256_bytes(raw_bytes),
                    size_bytes=len(raw_bytes),
                    producer_step=RAW_STEP,
                    producer_config_hash=rk,
                    created_at=tx.now_iso,
                ),
            )
            fk = fit_key(
                raw_sha256=raw.sha256,
                start_ms=segment.start_ms,
                end_ms=segment.end_ms,
                borrow_limit_ms=borrow_limit_for(segment.end_ms, nxt, duration),
                options=settings.fitting,
            )
            fit_bytes = b"fit:" + segment.id.encode()
            fit_rel = f"voice/fit/{segment.id}.wav"
            _write(project.root_path, fit_rel, fit_bytes)
            fitted = insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=project.id,
                    source_video_id=src.id,
                    kind="voice",
                    path=fit_rel,
                    sha256=sha256_bytes(fit_bytes),
                    size_bytes=len(fit_bytes),
                    producer_step=FIT_STEP,
                    producer_config_hash=fk,
                    created_at=tx.now_iso,
                ),
            )
            return insert_voice_artifact(
                tx,
                VoiceArtifact(
                    id=new_id(),
                    segment_id=segment.id,
                    artifact_id=fitted.id,
                    provider=config.provider_id,
                    model=effective_model(settings.voice.model, config.model) or "default",
                    voice=settings.voice.voice_id,
                    input_hash=rk,
                    config_hash=fk,
                    path=fit_rel,
                    duration_ms=segment.end_ms - segment.start_ms,
                    status=status,
                    created_at=tx.now_iso,
                    overflow_ms=120 if status == "failed" else 0,
                ),
            )

    return make


@pytest.fixture
def make_voice_track(app_db, project):
    """Registers a voice_track Artifact and records it through M4's record_voice_track.

    When every voice-enabled segment has a current voice, the artifact carries M4's
    voice_track_config_hash, so check_voice_dependencies reports it as current.
    """

    def make(source: SourceVideo) -> Artifact:
        report = check_voice_dependencies(app_db.connection(), source.id)
        with app_db.transaction() as tx:
            src = get_source_video(tx.conn, source.id)
            active = (
                list_active_segments(tx.conn, src.active_extraction_id)
                if src.active_extraction_id
                else []
            )
            if report.missing_segment_ids or report.overflow_segment_ids:
                config_hash = sha256_json({"incomplete": source.id})
            else:
                config_hash = voice_track_config_hash(active, list(report.voice_artifacts.values()))
            content = b"track:" + source.id.encode()
            rel = f"voice/track/{new_id()}.wav"
            _write(project.root_path, rel, content)
            art = insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=project.id,
                    source_video_id=source.id,
                    kind="voice_track",
                    path=rel,
                    sha256=sha256_bytes(content),
                    size_bytes=len(content),
                    producer_step=TRACK_STEP,
                    producer_config_hash=config_hash,
                    created_at=tx.now_iso,
                ),
            )
            record_voice_track(tx, source.id, art.id)
            return art

    return make


# --- pure seven-segment sets for the command and invalidation tests (Tasks 2-3) ------------


@pytest.fixture
def seven() -> list[Segment]:
    return build_pure_set(gap_ms=0)


@pytest.fixture
def seven_with_gaps() -> list[Segment]:
    return build_pure_set(gap_ms=200)


@pytest.fixture
def seven_with_gaps_for_move() -> list[Segment]:
    # A..G at 0, 2000, ..., 12000 (slot 1000, gap 1000)
    return build_pure_set(gap_ms=1000)


@pytest.fixture
def seven_mixed_status() -> list[Segment]:
    base = build_pure_set(gap_ms=0)
    statuses = ["pending", "failed", "complete", "complete", "stale", "context_stale", "complete"]
    out = []
    for s, st in zip(base, statuses, strict=True):
        text = None if st == "pending" else s.translated_text
        out.append(
            build_segment(
                **{
                    **s.model_dump(exclude={"content_hash"}),
                    "translated_text": text,
                    "translation_status": st,
                }
            )
        )
    return out


@pytest.fixture
def localization() -> LocalizationSettings:
    return editor_localization_settings()


def fixed_ids(n: int):
    it = iter([f"00000000-0000-4000-8000-{i:012d}" for i in range(1, n + 1)])
    return lambda: next(it)


def run_commands(active, cmds, duration_ms=60000, n=10):
    from frameflow.api.schemas.editor import SegmentCommand
    from frameflow.services.editor.commands import apply_segment_commands
    from pydantic import TypeAdapter

    adapter = TypeAdapter(SegmentCommand)
    return apply_segment_commands(
        active,
        [adapter.validate_python(c) for c in cmds],
        extraction_id=active[0].extraction_id,
        source_video_id=active[0].source_video_id,
        duration_ms=duration_ms,
        now_iso="2026-12-11T08:00:00.000Z",
        id_factory=fixed_ids(n),
    )
