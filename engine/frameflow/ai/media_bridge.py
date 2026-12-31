"""Scoped AI media operations using the existing worker, TTS providers and renderer."""

from __future__ import annotations

import base64
import json
import subprocess
import wave
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import UUID, uuid5

from frameflow.ai import local_listen
from frameflow.ai.retry import MAX_RETRIES
from frameflow.ai.runs import assert_run_write, run_voice_engine
from frameflow.db.repositories.artifacts import get_artifact_for_project, insert_artifact
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.repositories.jobs import check_attempt_fence, get_job
from frameflow.db.repositories.projects import get_project
from frameflow.db.repositories.sources import get_source_video_for_project
from frameflow.domain.artifact import Artifact
from frameflow.domain.enums import ArtifactKind, JobKind
from frameflow.domain.hashing import sha256_file, sha256_json
from frameflow.domain.types import new_id
from frameflow.domain.voice_engine import ENGINE_LABELS, is_clone_provider, not_installed_message
from frameflow.errors import DependenciesStale, NotFound, RevisionConflict, ValidationFailed
from frameflow.jobs.handlers import HandlerOutcome, JobContext, get_handler, register_handler
from frameflow.jobs.priority import run_background
from frameflow.jobs.service import create_job, enqueue_job
from frameflow.media.localization.voice_engine import effective_localization_settings
from frameflow.security.paths import resolve_existing_project_file, resolve_project_path

if TYPE_CHECKING:
    import sqlite3

    from frameflow.api.context import AppContext
    from frameflow.db.connection import Transaction
    from frameflow.domain.job import Job
    from frameflow.domain.localization import ProviderConfig
    from frameflow.domain.preset import LocalizationSettings
    from frameflow.domain.project import Project
    from frameflow.domain.source import SourceVideo
    from frameflow.domain.voice_engine import VoiceEngine
    from frameflow.providers.base import TTSAudio

MAX_MEDIA_BYTES = 8 * 1024 * 1024


def scoped_source(ctx: AppContext, run: dict[str, Any]) -> tuple[Project, SourceVideo]:
    project = get_project(ctx.db.connection(), run["project_id"])
    source = get_source_video_for_project(ctx.db.connection(), run["source_id"], run["project_id"])
    if project is None or source is None:
        raise NotFound("AI source not found")
    if source.editor_revision != run["expected_editor_revision"]:
        raise RevisionConflict(
            current_revision=source.editor_revision,
            current_active_extraction_id=source.active_extraction_id,
        )
    return project, source


def _run(argv: list[str], *, timeout_s: float = 60) -> subprocess.CompletedProcess[bytes]:
    return run_background(argv, timeout_s=timeout_s)


def _artifact(
    tx: Transaction,
    project_id: str,
    source_id: str,
    root: Path,
    path: Path,
    kind: ArtifactKind,
    config_hash: str,
    step: str = "ai_media",
) -> Artifact:
    return insert_artifact(
        tx,
        Artifact(
            id=new_id(),
            project_id=project_id,
            source_video_id=source_id,
            kind=kind,
            path=path.relative_to(root).as_posix(),
            sha256=sha256_file(path),
            size_bytes=path.stat().st_size,
            producer_step=step,
            producer_config_hash=config_hash,
            created_at=tx.now_iso,
        ),
    )


def _speech(ctx: AppContext, run: dict[str, Any]) -> dict[str, Any]:
    from frameflow.ai.content import get_speech_plan

    return get_speech_plan(ctx, run)


def _media_file(
    ctx: AppContext, run: dict[str, Any], artifact_id: str | None
) -> tuple[Project, SourceVideo, Path, Artifact | None]:
    project, source = scoped_source(ctx, run)
    root = Path(project.root_path)
    if artifact_id == source.id:
        # Models mix up the video's id with an artifact id; it means the original video.
        artifact_id = None
    if artifact_id:
        artifact = get_artifact_for_project(ctx.db.connection(), artifact_id, project.id)
        settings = source.localization_settings
        reference = settings.voice.reference_artifact_id if settings is not None else None
        if (
            artifact is not None and artifact_id == reference and artifact.status == "ready"
        ):
            # The video's own frozen reference voice: listening to it is how the model compares
            # the synthesized voice with the chosen speaker.
            return project, source, resolve_existing_project_file(root, artifact.path), artifact
        if artifact is None or artifact.source_video_id != source.id or artifact.status != "ready":
            raise NotFound(
                "Media artifact not available for this source. Omit artifact_id to use the "
                "original video, or pass an artifact id from a tool result (not a source id)."
            )
        # A run can inspect only its own outputs/evidence and this source's original media.
        if artifact.kind != "source":
            linked = (
                ctx.db.connection()
                .execute(
                    "SELECT 1 FROM ai_evidence WHERE run_id=? AND artifact_id=? UNION ALL "
                    "SELECT 1 FROM ai_audio_candidates WHERE run_id=? AND "
                    "(raw_artifact_id=? OR fitted_artifact_id=?) UNION ALL "
                    "SELECT 1 FROM ai_media_operations WHERE run_id=? AND result_json LIKE ?",
                    (
                        run["id"],
                        artifact_id,
                        run["id"],
                        artifact_id,
                        artifact_id,
                        run["id"],
                        f'%"{artifact_id}"%',
                    ),
                )
                .fetchone()
            )
            if linked is None and artifact_id not in _reused_candidate_artifact_ids(ctx, run):
                raise NotFound("Media artifact does not belong to this AI run")
        return project, source, resolve_existing_project_file(root, artifact.path), artifact
    if source.source_path is None:
        raise DependenciesStale("Download/import the source video before starting AI")
    return project, source, resolve_existing_project_file(root, source.source_path), None


def _evidence(
    ctx: AppContext,
    run: dict[str, Any],
    artifact: Artifact,
    kind: str,
    metadata: dict[str, Any],
    subject_id: str = "",
) -> str:
    speech = _speech(ctx, run)
    metadata = {**metadata, "created_turn": run["turn_count"]}
    with ctx.db.transaction() as tx:
        assert_run_write(tx, run)
        evidence_id = new_id()
        tx.conn.execute(
            "INSERT INTO ai_evidence VALUES(?,?,?,?,?,?,?,?,?)",
            (
                evidence_id,
                run["id"],
                run["expected_editor_revision"],
                speech["revision"],
                artifact.id,
                kind,
                subject_id,
                json.dumps(metadata),
                tx.now_iso,
            ),
        )
    return evidence_id


def _inline(path: Path, kind: str, mime: str) -> dict[str, Any]:
    if path.stat().st_size > MAX_MEDIA_BYTES:
        raise ValidationFailed("Media excerpt is too large; request a shorter excerpt")
    return {
        "type": kind,
        "mime_type": mime,
        "data_base64": base64.b64encode(path.read_bytes()).decode("ascii"),
    }


def get_frames(
    ctx: AppContext,
    run: dict[str, Any],
    timestamps_ms: list[int],
    artifact_id: str | None = None,
) -> dict[str, Any]:
    from frameflow.media.tools import resolve_ffmpeg_tools

    if not timestamps_ms or len(timestamps_ms) > 8:
        raise ValidationFailed("Request between one and eight frame timestamps")
    if not local_listen.accepts(run, "image"):
        # Frames the model cannot see are not evidence; sending them only gets the request
        # rejected. The user has to pick a connection with image input.
        raise ValidationFailed(
            "This AI connection cannot see images (its connection test found no image "
            "input), so video frames cannot be reviewed. Call request_review and ask the user "
            "to choose an AI connection that accepts images."
        )
    project, source, video, _ = _media_file(ctx, run, artifact_id)
    ffmpeg, _ = resolve_ffmpeg_tools(ctx.settings).require()
    root = Path(project.root_path)
    frames, media = [], []
    for timestamp in timestamps_ms:
        if (
            isinstance(timestamp, bool)
            or not isinstance(timestamp, int)
            or timestamp < 0
            or (source.duration_ms is not None and timestamp >= source.duration_ms)
        ):
            raise ValidationFailed("Frame timestamp is outside the source")
        path = resolve_project_path(root, f"ai/{run['id']}/evidence/{new_id()}.jpg")
        path.parent.mkdir(parents=True, exist_ok=True)
        cp = _run(
            [
                str(ffmpeg),
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                str(timestamp / 1000),
                "-i",
                str(video),
                "-frames:v",
                "1",
                "-vf",
                "scale=w='min(1280,iw)':h=-2",
                "-q:v",
                "3",
                str(path),
            ]
        )
        if cp.returncode or not path.is_file():
            raise ValidationFailed("Could not extract the requested video frame")
        block = _inline(path, "image", "image/jpeg")
        with ctx.db.transaction() as tx:
            artifact = _artifact(
                tx,
                project.id,
                source.id,
                root,
                path,
                ArtifactKind.thumbnail,
                sha256_json(
                    {"input": artifact_id or source.source_path, "timestamp_ms": timestamp}
                ),
            )
        eid = _evidence(
            ctx,
            run,
            artifact,
            "frame",
            {"timestamp_ms": timestamp, "input_artifact_id": artifact_id},
            artifact_id or source.id,
        )
        frames.append({"evidence_id": eid, "artifact_id": artifact.id, "timestamp_ms": timestamp})
        media.append(block)
    if sum(len(m["data_base64"]) for m in media) > MAX_MEDIA_BYTES * 4 // 3:
        raise ValidationFailed("Too many large frames; request fewer frames")
    return {"status": "ok", "frames": frames, "media": media, "coverage": "sampled frames only"}


# How each protocol gets audio evidence: suffix, MIME type and encoder. Gemini takes lossless
# FLAC; chat completions accepts only WAV or MP3, and 96 kbps is ample for 16 kHz mono speech.
_AUDIO_TRANSPORT: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "gemini_native": (
        ".flac",
        "audio/flac",
        ("-c:a", "flac", "-sample_fmt", "s16", "-compression_level", "5"),
    ),
    "openai_chat_completions": (".mp3", "audio/mpeg", ("-c:a", "libmp3lame", "-b:a", "96k")),
}


def _audio_evidence_block(ffmpeg: Path, path: Path, run: dict[str, Any]) -> dict[str, Any]:
    """Compress only the outbound evidence, preserving the saved WAV exactly.

    The protocol comes from the run's pinned connection snapshot. WAV is sent when the protocol
    is unknown, the encoder is missing or fails, or the result is not smaller. Compression
    happens once, when the excerpt is created; retries reuse the inline block.
    """
    snapshot = run.get("connection_snapshot")
    protocol = snapshot.get("protocol") if isinstance(snapshot, dict) else None
    transport = _AUDIO_TRANSPORT.get(protocol) if isinstance(protocol, str) else None
    if protocol == "openai_chat_completions":
        # OpenAI-compatible gateways vary in their accepted audio formats. Keep WAV for
        # custom endpoints, and use MP3 only for the documented OpenAI endpoint.
        base_url = snapshot.get("base_url") if isinstance(snapshot, dict) else None
        hostname = urlsplit(base_url).hostname if isinstance(base_url, str) else None
        if hostname != "api.openai.com":
            transport = None
    if transport is None:
        return _inline(path, "audio", "audio/wav")
    suffix, mime, codec = transport
    compressed = path.with_suffix(suffix)
    try:
        cp = _run(
            [
                str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(path), "-map", "0:a:0", "-vn", *codec, str(compressed),
            ],
            timeout_s=15,
        )
        if (
            cp.returncode == 0
            and compressed.is_file()
            and 0 < compressed.stat().st_size < path.stat().st_size
        ):
            return _inline(compressed, "audio", mime)
    except (OSError, subprocess.SubprocessError):
        pass  # Transport optimization must not prevent the original evidence review.
    finally:
        try:
            compressed.unlink(missing_ok=True)
        except OSError:
            pass
    return _inline(path, "audio", "audio/wav")


@dataclass(frozen=True)
class ExcerptInput:
    """Scoped media an audio excerpt is cut from (resolved on the coordinator thread)."""

    project: Project
    source: SourceVideo
    audio: Path
    original: Artifact | None
    artifact_id: str | None
    candidate_id: str | None


@dataclass(frozen=True)
class CutExcerpt:
    """A cut excerpt on disk with its outbound media block; nothing is saved in the database."""

    item: ExcerptInput
    path: Path
    block: dict[str, Any]
    start_ms: int
    end_ms: int
    actual_ms: int


def candidate_excerpt_inputs(
    ctx: AppContext, run: dict[str, Any], candidates: list[dict[str, Any]]
) -> dict[str, ExcerptInput]:
    """Excerpt inputs for candidates taken from ``candidate_views`` (already scoped to this run
    or its reused voice track), resolved without one ownership query per candidate."""
    project, source = scoped_source(ctx, run)
    root = Path(project.root_path)
    found: dict[str, ExcerptInput] = {}
    for candidate in candidates:
        artifact = get_artifact_for_project(
            ctx.db.connection(), candidate["artifact_id"], project.id
        )
        if artifact is None or artifact.source_video_id != source.id or artifact.status != "ready":
            continue
        found[candidate["id"]] = ExcerptInput(
            project, source, resolve_existing_project_file(root, artifact.path), artifact,
            artifact.id, candidate["id"],
        )
    return found


# An excerpt shorter than this is empty or a sliver past the end of the audio: never evidence
# (the same floor review_audio_candidates applies to a spoken line, MIN_SPEECH_MS).
MIN_EXCERPT_MS = 150
_NO_AUDIO = (
    "No audio in this range: the excerpt is empty or shorter than {ms} ms (the media may have "
    "no audio stream, or the range starts after its audio ends). Choose a range inside the audio."
)


def valid_audio_block(block: dict[str, Any]) -> bool:
    """True when an outbound audio block holds a non-empty WAV, MP3 or FLAC payload."""
    try:
        # The whole payload (at most MAX_MEDIA_BYTES): metadata chunks such as LIST/INFO can
        # push a WAV's data chunk far past any fixed header window.
        head = base64.b64decode(str(block.get("data_base64", "")), validate=True)
    except (ValueError, TypeError):
        return False
    mime = block.get("mime_type")
    if mime in ("audio/wav", "audio/x-wav"):
        if len(head) < 44 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return False
        position = 12
        while position + 8 <= len(head):
            chunk, size = head[position:position + 4], int.from_bytes(head[position + 4:position + 8], "little")
            if chunk == b"data":
                return size > 0
            position += 8 + size + (size & 1)
        return False
    if mime in ("audio/mpeg", "audio/mp3"):
        return len(head) > 128 and (head[:3] == b"ID3" or (head[0] == 0xFF and head[1] & 0xE0 == 0xE0))
    if mime == "audio/flac":
        return len(head) > 42 and head[:4] == b"fLaC"
    return False


def cut_excerpt(
    ffmpeg: Path, item: ExcerptInput, run: dict[str, Any], start_ms: int, end_ms: int,
    *, encode: bool = True,
) -> CutExcerpt:
    """Cut and encode one excerpt. Only files and subprocesses: safe in a worker thread.

    ``encode=False`` skips the outbound media block (the clip is transcribed locally instead).
    An empty or near-empty clip, or one whose payload is not valid audio, is refused here so it
    is never sent to a provider.
    """
    from frameflow.media.localization.wav import read_wav_info

    if not 0 <= start_ms < end_ms or end_ms - start_ms > 30000:
        raise ValidationFailed("Audio excerpt must be a positive interval of at most 30 seconds")
    root = Path(item.project.root_path)
    path = resolve_project_path(root, f"ai/{run['id']}/evidence/{new_id()}.wav")
    path.parent.mkdir(parents=True, exist_ok=True)
    cp = _run(
        [
            str(ffmpeg),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            str(start_ms / 1000),
            "-i",
            str(item.audio),
            "-t",
            str((end_ms - start_ms) / 1000),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(path),
        ]
    )
    if cp.returncode or not path.is_file():
        path.unlink(missing_ok=True)
        raise ValidationFailed("Could not extract audio; the selected media may have no audio")
    try:
        info = read_wav_info(path)
        actual_ms = round(info.frames * 1000 / info.sample_rate) if info.sample_rate else 0
    except (OSError, EOFError, ValueError, wave.Error):
        actual_ms = 0
    if actual_ms < MIN_EXCERPT_MS:
        path.unlink(missing_ok=True)
        raise ValidationFailed(_NO_AUDIO.format(ms=MIN_EXCERPT_MS))
    block = _audio_evidence_block(ffmpeg, path, run) if encode else {}
    if encode and not valid_audio_block(block):
        path.unlink(missing_ok=True)
        raise ValidationFailed("The audio excerpt could not be encoded as valid audio")
    return CutExcerpt(item, path, block, start_ms, end_ms, actual_ms)


def save_excerpt(
    ctx: AppContext,
    run: dict[str, Any],
    cut: CutExcerpt,
    extra_metadata: dict[str, Any] | None = None,
) -> str:
    """Save a cut excerpt as an artifact and an evidence row; returns the evidence ID."""
    item = cut.item
    root = Path(item.project.root_path)
    with ctx.db.transaction() as tx:
        artifact = _artifact(
            tx,
            item.project.id,
            item.source.id,
            root,
            cut.path,
            ArtifactKind.voice,
            sha256_json(
                {
                    "input": item.original.id if item.original else item.source.source_path,
                    "start": cut.start_ms,
                    "end": cut.end_ms,
                }
            ),
        )
    return _evidence(
        ctx,
        run,
        artifact,
        "audio",
        {
            "start_ms": cut.start_ms,
            "end_ms": cut.start_ms + cut.actual_ms,
            "input_artifact_id": item.artifact_id,
            "candidate_id": item.candidate_id,
            **(extra_metadata or {}),
        },
        item.candidate_id or item.artifact_id or item.source.id,
    )


def audio_excerpt(
    ctx: AppContext,
    run: dict[str, Any],
    *,
    artifact_id: str | None = None,
    start_ms: int = 0,
    end_ms: int = 10000,
    candidate_id: str | None = None,
) -> dict[str, Any]:
    from frameflow.media.tools import resolve_ffmpeg_tools

    if not 0 <= start_ms < end_ms or end_ms - start_ms > 30000:
        raise ValidationFailed("Audio excerpt must be a positive interval of at most 30 seconds")
    if candidate_id:
        # The run's own candidates, or the reused voice track's (same source as candidate_views).
        candidate = next(
            (c for c in candidate_views(ctx, run) if c["id"] == candidate_id), None
        )
        if candidate is None:
            raise NotFound("Audio candidate not found")
        artifact_id = candidate["artifact_id"]
    project, source, audio, original = _media_file(ctx, run, artifact_id)
    ffmpeg, _ = resolve_ffmpeg_tools(ctx.settings).require()
    hears = local_listen.accepts(run, "audio")
    cut = cut_excerpt(
        ffmpeg,
        ExcerptInput(project, source, audio, original, artifact_id, candidate_id),
        run,
        start_ms,
        end_ms,
        encode=hears,
    )
    if not hears:
        return _transcribed_excerpt(ctx, run, cut, candidate_id, original)
    eid = save_excerpt(ctx, run, cut)
    return {
        "status": "ok",
        "evidence_id": eid,
        "media": [cut.block],
        "coverage": {"start_ms": start_ms, "end_ms": start_ms + cut.actual_ms},
    }


LOCAL_ASR_UNAVAILABLE = (
    "This AI connection cannot hear audio, and local speech recognition is not available "
    "(install the speech-recognition model under Models), so this audio cannot be reviewed. "
    "Do not request it again: call request_review and ask the user to install the model or "
    "choose an AI connection that accepts audio."
)


def excerpt_language(candidate_id: str | None, original: Artifact | None) -> str | None:
    """Vietnamese for synthesized or rendered speech; detected for the source and references."""
    if candidate_id or (original is not None and original.kind in ("voice", "voice_track", "render")):
        return "vi"
    return None


def _transcribed_excerpt(
    ctx: AppContext,
    run: dict[str, Any],
    cut: CutExcerpt,
    candidate_id: str | None,
    original: Artifact | None,
) -> dict[str, Any]:
    """The excerpt as local transcript and metrics, for a model that cannot hear audio."""
    heard = local_listen.transcript(
        ctx, cut.path, language=excerpt_language(candidate_id, original)
    )
    if heard is None:
        cut.path.unlink(missing_ok=True)
        raise ValidationFailed(LOCAL_ASR_UNAVAILABLE)
    eid = save_excerpt(
        ctx, run, cut, {"delivery": local_listen.DELIVERY, "transcript": heard["text"][:2000]}
    )
    return {
        "status": "ok",
        "evidence_id": eid,
        "coverage": {"start_ms": cut.start_ms, "end_ms": cut.start_ms + cut.actual_ms},
        "audio_transcript": {
            "text": heard["text"],
            "segments": heard["segments"],
            "language": heard["language"],
        },
        "audio_metrics": heard["metrics"],
        "note": local_listen.TRANSCRIPT_NOTE,
    }


def _operation(
    ctx: AppContext,
    run: dict[str, Any],
    tool: str,
    payload: dict[str, Any],
    create: Callable[[Transaction], Job] | None,
) -> dict[str, Any]:
    """Atomic enqueue/receipt; repeat tool delivery resolves the original child job."""
    with ctx.db.transaction() as tx:
        assert_run_write(tx, run)
        row = tx.conn.execute(
            "SELECT * FROM ai_media_operations WHERE run_id=? AND command_id=?",
            (run["id"], run["command_id"]),
        ).fetchone()
        if row:
            if row["tool"] != tool:
                raise ValidationFailed("Operation token was reused for a different tool")
            if row["result_json"]:
                saved: dict[str, Any] = json.loads(row["result_json"])
                return saved
            job = get_job(tx.conn, row["job_id"])
            if job is None:
                raise NotFound("AI media job not found")
            if job.state in ("queued", "running", "created"):
                return {"status": "waiting_job", "job_id": job.id}
            if job.state != "completed":
                return {
                    "status": "error",
                    "job_id": job.id,
                    "error": job.error_detail or f"Media job {job.state}",
                }
            result = {"status": "ok", "job_id": job.id, "artifact_id": job.output_artifact_id}
            tx.conn.execute(
                "UPDATE ai_media_operations SET result_json=? WHERE id=?",
                (json.dumps(result), row["id"]),
            )
            return result
        if create is None:
            raise TypeError("This AI media operation has no saved receipt to resolve")
        job = create(tx)
        tx.conn.execute(
            "INSERT INTO ai_media_operations VALUES(?,?,?,?,?,?,?)",
            (new_id(), run["id"], run["command_id"], tool, job.id, json.dumps(payload), None),
        )
        if ctx.worker is not None:
            tx.after_commit(ctx.worker.wake)
        return {"status": "waiting_job", "job_id": job.id}


def synthesize(
    ctx: AppContext, run: dict[str, Any], utterance_ids: list[str] | None = None
) -> dict[str, Any]:
    from frameflow.db.repositories.localization import get_effective_provider_config
    from frameflow.domain.localization import ProviderRole

    project, source = scoped_source(ctx, run)
    speech = _speech(ctx, run)
    if not speech["utterances"] or speech.get("stale") or source.localization_settings is None:
        raise ValidationFailed("Save a speech plan and configure the video's TTS/reference first")
    engine = run_voice_engine(run, ctx.db.connection())
    settings = effective_localization_settings(ctx.db.connection(), source, engine=engine)
    assert settings is not None
    voice = settings.voice
    # The AI requires a library reference for the frozen clone engine.
    refused = _ai_auto_voice_refusal(ctx, source, settings=settings, engine=engine)
    if refused is not None:
        return refused
    config = get_effective_provider_config(ctx.db.connection(), voice.provider, ProviderRole.tts)
    if config is None:
        raise ValidationFailed("The selected TTS provider is not configured")
    if is_clone_provider(voice.provider):
        from frameflow.providers.runtime import current_localization_runtime

        spec = current_localization_runtime().registry.get(config.adapter)
        availability = spec.availability(config) if spec.availability else None
        if availability is not None and not availability.available:
            return {
                "status": "waiting_review",
                "issues": [
                    {
                        "type": "voice_engine_not_installed",
                        "detail": (
                            not_installed_message(engine)
                            if availability.reason == "LOCAL_MODEL_MISSING"
                            else availability.detail
                        ),
                    }
                ],
            }
    known = {u["id"] for u in speech["utterances"]}
    if utterance_ids is not None and (not utterance_ids or set(utterance_ids) - known):
        raise ValidationFailed("Select valid speech-plan utterances")
    payload = {
        "ai_operation": "utterance_tts",
        "run_id": run["id"],
        "source_id": source.id,
        "editor_revision": source.editor_revision,
        "connection_id": run["connection_id"],
        "connection_revision": run["connection_revision"],
        "speech_revision": speech["revision"],
        "utterances": speech["utterances"],
        "utterance_ids": utterance_ids,
        "settings": settings.model_dump(mode="json"),
        "voice_engine": engine.value,
        "voice_config": config.model_dump(mode="json"),
        "fresh_voice": (run.get("checkpoint") or {}).get("start_from") == "voice",
    }

    def create(tx: Transaction) -> Job:
        job = create_job(
            tx,
            kind=JobKind.tts,
            project_id=project.id,
            source_video_id=source.id,
            input_snapshot_hash=sha256_json(payload),
            max_attempts=1 + MAX_RETRIES,
        )
        set_job_input(tx, job.id, payload)
        return enqueue_job(tx, job.id)

    result = _operation(ctx, run, "synthesize_utterances", payload, create)
    if result["status"] == "ok":
        result["candidates"] = candidate_views(ctx, run)
    return result


def _ai_auto_voice_refusal(
    ctx: AppContext,
    source: SourceVideo,
    *,
    settings: LocalizationSettings | None = None,
    engine: VoiceEngine | None = None,
) -> dict[str, Any] | None:
    """Accept the video's frozen reference, including an explicit upload in Setup."""
    from frameflow.ai import setup_tools as setup

    effective = settings or source.localization_settings
    assert effective is not None
    voice = effective.voice
    chosen = None
    if is_clone_provider(voice.provider) and voice.reference_artifact_id:
        chosen = get_artifact_for_project(
            ctx.db.connection(), voice.reference_artifact_id, source.project_id
        )
        if (chosen is not None and chosen.kind == "voice_reference"
                and chosen.status == "ready" and chosen.sha256 == voice.reference_sha256):
            # A source reference chosen in Setup is authoritative. It need not also be
            # present in the voice library (for example, the user uploaded it directly).
            return None
    library = setup._library(ctx)
    if not library:
        return setup._voice_library_empty()  # pauses the run: add a voice to the voice library
    return {
            "status": "error",
            "issues": [
                {
                    "type": "voice_reference_required",
                    "detail": f"AI auto speaks with the video's voice engine ({ENGINE_LABELS[engine or run_voice_engine({'source_id': source.id}, ctx.db.connection())]}) and a saved reference. Select one in Setup, or call "
                    "list_voice_references, then select_voice_reference, before "
                    "synthesize_utterances.",
                }
            ],
    }


def reused_voice_track(ctx: AppContext, run: Mapping[str, Any]) -> sqlite3.Row | None:
    """The voice track an earlier run made for this exact speech plan, when it still matches.

    A retry or a resumed run is a new run; without this it would synthesize and listen to every
    line again although nothing that affects the voice changed.

    A run restarted from the voice step ("Tạo voice") asked for a fresh voice, so it reuses nothing.
    """
    if (run.get("checkpoint") or {}).get("start_from") == "voice":
        return None
    _, source = scoped_source(ctx, dict(run))
    speech = _speech(ctx, dict(run))
    conn = ctx.db.connection()
    earlier: sqlite3.Row | None = conn.execute(
        "SELECT * FROM ai_voice_tracks WHERE source_id=? AND editor_revision=? "
        "AND speech_revision=? AND run_id<>? ORDER BY rowid DESC LIMIT 1",
        (source.id, source.editor_revision, speech["revision"], run["id"]),
    ).fetchone()
    if earlier is not None and voice_matches_settings(
        conn, run, source, speech["utterances"], earlier
    ):
        return earlier
    return None


def _reused_candidate_artifact_ids(ctx: AppContext, run: Mapping[str, Any]) -> set[str]:
    """Audio artifacts of the reused voice track's candidates; this run may listen to them."""
    reused = reused_voice_track(ctx, run)
    if reused is None:
        return set()
    found: set[str] = set()
    for cid in json.loads(reused["candidates_json"]):
        row = (
            ctx.db.connection()
            .execute(
                "SELECT raw_artifact_id, fitted_artifact_id FROM ai_audio_candidates "
                "WHERE id=? AND run_id=?",
                (cid, reused["run_id"]),
            )
            .fetchone()
        )
        if row is not None:
            found.update(a for a in (row["raw_artifact_id"], row["fitted_artifact_id"]) if a)
    return found


def candidate_views(ctx: AppContext, run: dict[str, Any]) -> list[dict[str, Any]]:
    speech = _speech(ctx, run)
    rows = (
        ctx.db.connection()
        .execute(
            "SELECT * FROM ai_audio_candidates WHERE run_id=? AND speech_revision=? "
            "AND editor_revision=? ORDER BY rowid",
            (run["id"], speech["revision"], run["expected_editor_revision"]),
        )
        .fetchall()
    )
    if not rows and (reused := reused_voice_track(ctx, run)) is not None:
        ids = json.loads(reused["candidates_json"])
        rows = [
            r for cid in ids
            if (r := ctx.db.connection().execute(
                "SELECT * FROM ai_audio_candidates WHERE id=? AND run_id=?",
                (cid, reused["run_id"]),
            ).fetchone()) is not None
        ]
    return [
        {
            "id": r["id"],
            "utterance_id": r["utterance_id"],
            "status": r["status"],
            "artifact_id": r["fitted_artifact_id"] or r["raw_artifact_id"],
            "duration_ms": r["duration_ms"],
            "fit": json.loads(r["fit_json"]),
            "technical_report": json.loads(r["report_json"]),
        }
        for r in rows
    ]


def voice_matches_settings(
    conn: sqlite3.Connection,
    run: Mapping[str, Any],
    source: SourceVideo,
    utterances: list[dict[str, Any]],
    track_row: sqlite3.Row,
) -> bool:
    """Whether a saved voice track was made with the voice, engine and fitting the video uses now.

    Each candidate's raw-audio key and fit must equal what synthesis would produce today for the
    same utterances, so a changed voice, reference, model, seed, text or fitting never reuses it.
    """
    from frameflow.db.repositories.localization import get_effective_provider_config
    from frameflow.domain.localization import ProviderRole
    from frameflow.media.localization.fitting import borrow_limit_for, plan_fit, raw_tts_key

    if source.localization_settings is None:
        return False
    engine = run_voice_engine(run, conn)
    if track_row["voice_engine"] is not None and track_row["voice_engine"] != engine.value:
        return False
    settings = effective_localization_settings(conn, source, engine=engine)
    if settings is None:
        return False
    config = get_effective_provider_config(conn, settings.voice.provider, ProviderRole.tts)
    if config is None:
        return False
    saved: dict[str, sqlite3.Row] = {}
    for cid in json.loads(track_row["candidates_json"]):
        row = conn.execute(
            "SELECT utterance_id, synthesis_hash, duration_ms, fit_json, status "
            "FROM ai_audio_candidates WHERE id=? AND run_id=?",
            (cid, track_row["run_id"]),
        ).fetchone()
        if row is None or row["status"] != "ready":
            return False
        saved[row["utterance_id"]] = row
    enabled = [u for u in utterances if u.get("voice_enabled", True)]
    if set(saved) != {u["id"] for u in enabled}:
        return False
    ordered = sorted(utterances, key=lambda u: u["start_ms"])
    for u in enabled:
        row = saved[u["id"]]
        key = raw_tts_key(
            text=u["spoken_text"],
            config=config,
            voice=settings.voice,
            seed_variant=u.get("seed_variant", 0),
        )
        if row["synthesis_hash"] != key:
            return False
        following = next(
            (o["start_ms"] for o in ordered if o["start_ms"] >= u["end_ms"] and o["id"] != u["id"]),
            None,
        )
        fit = plan_fit(
            raw_ms=row["duration_ms"],
            start_ms=u["start_ms"],
            end_ms=u["end_ms"],
            borrow_limit_ms=borrow_limit_for(
                u["end_ms"], following, source.duration_ms or u["end_ms"]
            ),
            options=settings.fitting,
        )
        if json.loads(row["fit_json"]) != json.loads(json.dumps(fit.as_dict())):
            return False
    return True


def enqueue_render(ctx: AppContext, run: dict[str, Any], *, final: bool = False) -> dict[str, Any]:
    from frameflow.api.routes.render import renderer
    from frameflow.db.repositories.snapshots import insert_render_snapshot
    from frameflow.services.render import build_snapshot_body, prepare_render_inputs

    project, source = scoped_source(ctx, run)
    speech = _speech(ctx, run)
    track_row = (
        ctx.db.connection()
        .execute(
            "SELECT * FROM ai_voice_tracks WHERE run_id=? AND editor_revision=? AND speech_revision=?",
            (run["id"], source.editor_revision, speech["revision"]),
        )
        .fetchone()
    )
    if track_row is None:
        # A retry or a resumed run is a new run: it can use the voice an earlier run already made
        # for this exact plan, when that voice still matches the video's voice settings.
        track_row = reused_voice_track(ctx, run)
    if track_row is None:
        raise DependenciesStale("Generate fitting voice audio for the current speech plan first")
    track = get_artifact_for_project(ctx.db.connection(), track_row["artifact_id"], project.id)
    if track is None:
        raise DependenciesStale("AI voice track is missing")
    candidates = []
    for cid in json.loads(track_row["candidates_json"]):
        row = (
            ctx.db.connection()
            .execute(
                "SELECT fitted_artifact_id FROM ai_audio_candidates WHERE id=? AND run_id=?",
                (cid, track_row["run_id"]),
            )
            .fetchone()
        )
        artifact = (
            get_artifact_for_project(ctx.db.connection(), row[0], project.id) if row else None
        )
        if artifact is None:
            raise DependenciesStale("A selected AI voice candidate is missing")
        candidates.append(artifact)
    prepared = prepare_render_inputs(ctx.db, project)
    metadata = renderer(ctx)
    purpose = "final" if final else "preview"

    def create(tx: Transaction) -> Job:
        body = build_snapshot_body(
            tx.conn,
            project=project,
            source_id=source.id,
            expected_editor_revision=source.editor_revision,
            voice_artifact_ids=None,
            prepared=prepared,
            renderer={
                **metadata,
                "ai_run": run["id"],
                "ai_speech_revision": str(speech["revision"]),
            },
            ai_voice=(track, candidates),
        )
        snapshot = insert_render_snapshot(
            tx, project_id=project.id, source_video_id=source.id, body=body
        )
        job = create_job(
            tx,
            kind=JobKind.render if final else JobKind.preview_render,
            project_id=project.id,
            source_video_id=source.id,
            input_snapshot_hash=snapshot.canonical_sha256,
            max_attempts=1 + MAX_RETRIES,
        )
        set_job_input(tx, job.id, {"snapshot_id": snapshot.id, "purpose": purpose})
        return enqueue_job(tx, job.id)

    return _operation(
        ctx,
        run,
        "render_final" if final else "render_preview",
        {"purpose": purpose, "speech_revision": speech["revision"]},
        create,
    )


def _project_id(ctx: JobContext) -> str:
    # synthesize() always queues the job with its project.
    assert ctx.job.project_id is not None
    return ctx.job.project_id


def _tts_fence(
    app: AppContext,
    ctx: JobContext,
    payload: dict[str, Any],
    conn: sqlite3.Connection | None = None,
) -> SourceVideo:
    from frameflow.domain.preset import LocalizationSettings

    if conn is None:
        conn = ctx.db.connection()
    check_attempt_fence(
        conn,
        job_id=ctx.job.id,
        attempt_id=ctx.attempt.id,
        input_snapshot_hash=ctx.job.input_snapshot_hash,
    )
    row = conn.execute("SELECT * FROM ai_runs WHERE id=?", (payload["run_id"],)).fetchone()
    # "queued": the run was interrupted while this job was working and continues shortly.
    if row is None or row["state"] not in ("queued", "running", "waiting_job"):
        raise DependenciesStale("AI run is no longer active")
    connection = conn.execute(
        "SELECT revision FROM ai_connections WHERE id=?", (payload["connection_id"],)
    ).fetchone()
    if connection is None or connection[0] != payload["connection_revision"]:
        raise DependenciesStale("AI connection changed while audio was being generated")
    source = get_source_video_for_project(conn, payload["source_id"], _project_id(ctx))
    if source is None or source.editor_revision != payload["editor_revision"]:
        raise DependenciesStale("Speech source changed while audio was being generated")
    from frameflow.domain.voice_engine import VoiceEngine

    current_settings = (
        effective_localization_settings(conn, source, engine=VoiceEngine(payload["voice_engine"]))
        if payload.get("voice_engine")
        else source.localization_settings
    )
    if current_settings != LocalizationSettings.model_validate(payload["settings"]):
        raise DependenciesStale("TTS settings changed during generation")
    return source


def _synthesize_one(
    app: AppContext,
    ctx: JobContext,
    payload: dict[str, Any],
    utterance: dict[str, Any],
    config: ProviderConfig,
    settings: LocalizationSettings,
) -> None:
    from frameflow.ai.quality import analyze_wav
    from frameflow.domain.localization import effective_model
    from frameflow.media.localization.fitting import borrow_limit_for, plan_fit, raw_tts_key
    from frameflow.media.localization.wav import read_wav_info, wav_duration_ms, write_fitted
    from frameflow.providers.base import ReferenceVoice, TTSRequest
    from frameflow.providers.ledger import (
        ProviderCallSpec,
        idempotency_key_for,
        provider_response_commit,
        record_provider_success,
        run_provider_call,
    )
    from frameflow.providers.runtime import (
        build_tts_for_config,
        current_localization_runtime,
        is_local_config,
    )

    candidate_id = str(uuid5(UUID(ctx.job.id), utterance["id"]))
    # A new job can generate its own candidate. A retry of this job reuses the result it saved.
    if ctx.db.connection().execute(
        "SELECT 1 FROM ai_audio_candidates WHERE id=?", (candidate_id,)
    ).fetchone():
        return

    root = ctx.project_root
    key = raw_tts_key(
        text=utterance["spoken_text"],
        config=config,
        voice=settings.voice,
        seed_variant=utterance.get("seed_variant", 0),
    )
    # A new plan, or a new run for the same video (retry, resume), can reuse identical raw
    # inference; the key covers text, voice settings and seed. Fitting is recomputed for its timing.
    # A voice-step restart ("Tạo voice") wants fresh inference, so it only reuses its own run's.
    fresh_voice = bool(payload.get("fresh_voice"))
    cached = (
        ctx.db.connection()
        .execute(
            "SELECT raw_artifact_id FROM ai_audio_candidates WHERE source_id=? AND synthesis_hash=? "
            "AND raw_artifact_id IS NOT NULL"
            + (" AND run_id=?" if fresh_voice else "")
            + " ORDER BY created_at DESC LIMIT 1",
            (payload["source_id"], key, *((payload["run_id"],) if fresh_voice else ())),
        )
        .fetchone()
    )
    raw = (
        get_artifact_for_project(ctx.db.connection(), cached[0], _project_id(ctx))
        if cached
        else None
    )
    if raw is not None:
        try:
            path = resolve_existing_project_file(root, raw.path)
            if sha256_file(path) != raw.sha256:
                raw = None
        except (OSError, NotFound):
            raw = None
    audio = current_localization_runtime().audio
    audio.ensure_available()
    directory = ctx.work_dir / "ai-voice" / sha256_json(utterance["id"])[:24]
    directory.mkdir(parents=True, exist_ok=True)
    if raw is None:
        provider = build_tts_for_config(config)
        reference = None
        v = settings.voice
        if v.reference_artifact_id:
            art = get_artifact_for_project(
                ctx.db.connection(), v.reference_artifact_id, _project_id(ctx)
            )
            if art is None or art.sha256 != v.reference_sha256 or art.kind != "voice_reference":
                raise DependenciesStale("Voice reference changed or is missing")
            path = resolve_existing_project_file(root, art.path)
            if sha256_file(path) != art.sha256:
                raise DependenciesStale("Voice reference file changed")
            # VoiceSettings requires artifact, hash and transcript together.
            assert v.reference_text is not None
            reference = ReferenceVoice(
                path=str(path), sha256=art.sha256, transcript=v.reference_text
            )
        request = TTSRequest(
            provider_id=config.provider_id,
            adapter=config.adapter,
            model=effective_model(v.model, config.model),
            options=config.options,
            voice_id=v.voice_id,
            text=utterance["spoken_text"],
            reference=reference,
            seed_variant=utterance.get("seed_variant", 0),
        )

        def persist(value: TTSAudio) -> Artifact:
            src = directory / f"{new_id()}.{value.container}"
            src.write_bytes(value.data)
            dst = directory / f"{new_id()}.raw.wav"
            audio.normalize(src, dst, run=ctx.run_subprocess)
            _tts_fence(app, ctx, payload)
            with ctx.db.transaction() as tx:
                return _artifact(
                    tx,
                    _project_id(ctx),
                    payload["source_id"],
                    root,
                    dst,
                    ArtifactKind.voice,
                    key,
                    "ai_tts_raw",
                )

        _tts_fence(app, ctx, payload)
        if is_local_config(config):
            raw = persist(provider.synthesize(request, idempotency_key=None, cancel=ctx.cancel))
        else:
            idem = (
                idempotency_key_for(ctx.job.id, key)
                if provider.capabilities.supports_idempotency_key
                else None
            )

            def validate(tx: Transaction) -> None:
                _tts_fence(app, ctx, payload, tx.conn)

            call = run_provider_call(
                ctx.db,
                attempt_id=ctx.attempt.id,
                spec=ProviderCallSpec(
                    config.provider_id, "tts", None, key, provider.billing_units(request), idem
                ),
                send=lambda: provider.synthesize(request, idempotency_key=idem, cancel=ctx.cancel),
                pre_send_validate=validate,
            )
            with provider_response_commit(ctx.db, call):
                raw = persist(call.value)
                with ctx.db.transaction() as tx:
                    record_provider_success(
                        tx,
                        call.request.id,
                        response_artifact_id=raw.id,
                        response_hash=call.value.body_sha256,
                    )
    raw_path = resolve_existing_project_file(root, raw.path)
    duration = wav_duration_ms(read_wav_info(raw_path))
    ordered = sorted(payload["utterances"], key=lambda u: u["start_ms"])
    following = next(
        (
            u["start_ms"]
            for u in ordered
            if u["start_ms"] >= utterance["end_ms"] and u["id"] != utterance["id"]
        ),
        None,
    )
    source = _tts_fence(app, ctx, payload)
    fit = plan_fit(
        raw_ms=duration,
        start_ms=utterance["start_ms"],
        end_ms=utterance["end_ms"],
        borrow_limit_ms=borrow_limit_for(
            utterance["end_ms"], following, source.duration_ms or utterance["end_ms"]
        ),
        options=settings.fitting,
    )
    report = analyze_wav(raw_path)
    fitted = None
    if fit.kind != "overflow" and report["status"] == "pass":
        stretched = raw_path
        if fit.speed > 1:
            stretched = directory / f"{new_id()}.speed.wav"
            audio.time_stretch(raw_path, stretched, fit.speed, run=ctx.run_subprocess)
        dst = directory / f"{new_id()}.fitted.wav"
        write_fitted(stretched, dst, target_ms=fit.voice_end_ms - fit.voice_start_ms)
        with ctx.db.transaction() as tx:
            fitted = _artifact(
                tx,
                _project_id(ctx),
                source.id,
                root,
                dst,
                ArtifactKind.voice,
                sha256_json(fit.as_dict()),
                "ai_tts_fitted",
            )
    with ctx.db.transaction() as tx:
        _tts_fence(app, ctx, payload, tx.conn)
        tx.conn.execute(
            "INSERT INTO ai_audio_candidates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                candidate_id,
                payload["run_id"],
                source.id,
                utterance["id"],
                payload["speech_revision"],
                payload["editor_revision"],
                key,
                raw.id,
                fitted.id if fitted else None,
                "ready" if fitted else "needs_repair",
                duration,
                json.dumps(fit.as_dict()),
                json.dumps(report),
                tx.now_iso,
            ),
        )


def handle_ai_tts(app: AppContext, ctx: JobContext, payload: dict[str, Any]) -> HandlerOutcome:
    from frameflow.domain.localization import ProviderConfig
    from frameflow.domain.preset import LocalizationSettings
    from frameflow.media.localization.wav import TrackEntry, assemble_voice_track

    config = ProviderConfig.model_validate(payload["voice_config"])
    settings = LocalizationSettings.model_validate(payload["settings"])
    enabled = [u for u in payload["utterances"] if u.get("voice_enabled", True)]
    selected = set(payload["utterance_ids"] or [u["id"] for u in enabled])
    for i, utterance in enumerate(enabled):
        ctx.cancel.raise_if_cancelled()
        if utterance["id"] in selected:
            _synthesize_one(app, ctx, payload, utterance, config, settings)
        ctx.progress((i + 1) / max(1, len(enabled)), f"AI voice {i + 1} / {len(enabled)}")
    source = _tts_fence(app, ctx, payload)
    rows = (
        ctx.db.connection()
        .execute(
            "SELECT * FROM ai_audio_candidates WHERE run_id=? AND speech_revision=? "
            "AND editor_revision=? ORDER BY rowid",
            (payload["run_id"], payload["speech_revision"], payload["editor_revision"]),
        )
        .fetchall()
    )
    latest = {r["utterance_id"]: r for r in rows}
    # Reuse unchanged raw candidates across speech revisions without repeating TTS inference.
    for u in enabled:
        if u["id"] not in latest:
            _synthesize_one(app, ctx, payload, u, config, settings)
    rows = (
        ctx.db.connection()
        .execute(
            "SELECT * FROM ai_audio_candidates WHERE run_id=? AND speech_revision=? "
            "AND editor_revision=? ORDER BY rowid",
            (payload["run_id"], payload["speech_revision"], payload["editor_revision"]),
        )
        .fetchall()
    )
    latest = {r["utterance_id"]: r for r in rows}
    if any(latest[u["id"]]["status"] != "ready" for u in enabled):
        # Job succeeded at measuring candidates; the agent must repair overflow/technical issues.
        return HandlerOutcome("completed")

    def fitted_file(utterance_id: str) -> Path:
        fitted = get_artifact_for_project(
            ctx.db.connection(), latest[utterance_id]["fitted_artifact_id"], _project_id(ctx)
        )
        assert fitted is not None
        return resolve_existing_project_file(ctx.project_root, fitted.path)

    entries = [TrackEntry(u["start_ms"], fitted_file(u["id"])) for u in enabled]
    path = ctx.work_dir / f"{new_id()}.ai-track.wav"
    assemble_voice_track(
        entries,
        duration_ms=source.duration_ms or max((u["end_ms"] for u in enabled), default=0),
        dst=path,
    )
    with ctx.db.transaction() as tx:
        # Fence in the same write transaction as the track insert. A cancellation or replacement
        # attempt between a standalone check and BEGIN must not let a stale worker publish audio.
        _tts_fence(app, ctx, payload, tx.conn)
        ids = [latest[u["id"]]["id"] for u in enabled]
        key = sha256_json({"candidates": ids, "plan": payload["speech_revision"]})
        artifact = _artifact(
            tx,
            _project_id(ctx),
            source.id,
            ctx.project_root,
            path,
            ArtifactKind.voice_track,
            key,
            "ai_voice_track",
        )
        tx.conn.execute(
            "INSERT OR REPLACE INTO ai_voice_tracks(run_id, source_id, editor_revision, "
            "speech_revision, artifact_id, candidates_json, config_hash, voice_engine) VALUES(?,?,?,?,?,?,?,?)",
            (
                payload["run_id"],
                source.id,
                source.editor_revision,
                payload["speech_revision"],
                artifact.id,
                json.dumps(ids),
                key,
                payload.get("voice_engine"),
            ),
        )
    return HandlerOutcome("completed", output_artifact_id=artifact.id)


def install_ai_media(ctx: AppContext) -> None:
    legacy = get_handler(JobKind.tts)

    def dispatch(job_ctx: JobContext) -> HandlerOutcome:
        payload = get_job_input(job_ctx.db.connection(), job_ctx.job.id)
        if isinstance(payload, dict) and payload.get("ai_operation") == "utterance_tts":
            return handle_ai_tts(ctx, job_ctx, payload)
        return legacy(job_ctx)

    register_handler(JobKind.tts, dispatch)
