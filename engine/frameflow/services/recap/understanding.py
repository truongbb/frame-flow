from dataclasses import asdict, dataclass
from pathlib import Path

from frameflow.db.repositories.projects import get_project
from frameflow.domain.hashing import sha256_json
from frameflow.errors import BackendUnavailable, ModelNotInstalled, NotFound
from frameflow.media.audio import extract_wav
from frameflow.media.extraction.asr import ASR_SAMPLE_RATE, validate_asr_cues
from frameflow.media.extraction.backends import default_backend_registry
from frameflow.media.extraction.cues import Cue
from frameflow.media.extraction.ocr import classify_ocr_result, merge_ocr_samples
from frameflow.media.probe import probe_media, select_dialogue_stream
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.security.paths import resolve_project_path

from .language import detect_source_language
from .scenes import Scene, build_scene_map, sample_frames

LANGUAGE_ALIASES = {
    "ja": "ja", "jpn": "ja", "ko": "ko", "kor": "ko",
    "zh": "zh", "zho": "zh", "chi": "zh", "vi": "vi", "vie": "vi",
}


@dataclass(frozen=True)
class UnderstandingResult:
    transcript: list[Cue]
    language: str
    scenes: list[Scene]
    status: str
    model_id: str
    config_hash: str
    transcript_artifact_id: str | None = None
    error_code: str | None = None

    def to_dict(self):
        return asdict(self)


def analyze_cues(video_path, cues, *, frames=(), duration_ms=None, language=None, models=()):
    cues = sorted(cues, key=lambda cue: cue.start_ms)
    language = language or (detect_source_language(" ".join(c.text for c in cues)) if cues else "und")
    scenes = build_scene_map(video_path, cues, frames=frames, duration_ms=duration_ms)
    error = (
        "recap_no_transcript" if not cues else
        "recap_low_scene_confidence" if not scenes or min(s.confidence for s in scenes) < 0.6 else None
    )
    digest = sha256_json({"algorithm": 1, "language": language, "models": [asdict(m) for m in models]})
    return UnderstandingResult(
        cues, language, scenes, "needs_review" if error else "complete",
        "+".join(model.model_id for model in models) or "local", digest, error_code=error,
    )


def recognize_asr(backend, wav, *, language, cancel, duration_ms):
    raw = backend.transcribe(wav, language=language, cancel=cancel, progress=lambda _: None)
    cues, _ = validate_asr_cues(raw, duration_ms=duration_ms)
    if language is None and cues:
        detected = detect_source_language(" ".join(c.text for c in cues))
        if detected in LANGUAGE_ALIASES:
            raw = backend.transcribe(wav, language=detected, cancel=cancel, progress=lambda _: None)
            labeled, _ = validate_asr_cues(raw, duration_ms=duration_ms)
            if labeled:
                return labeled, detected
    return cues, language


def source_row(conn, project_id, recap_id, item_id):
    row = conn.execute(
        """SELECT i.source_language,a.rel_path,a.sha256 FROM recap_items i
        JOIN recap_artifacts a ON a.id=i.source_artifact_id AND a.item_id=i.id
        WHERE i.id=? AND i.recap_project_id=? AND a.recap_project_id=?
          AND a.project_id=? AND a.status='ready' AND a.kind='video'""",
        (item_id, recap_id, recap_id, project_id),
    ).fetchone()
    if row is None:
        raise NotFound("Imported recap video not found")
    return row


def understand_item(ctx, item_id: str) -> UnderstandingResult:
    conn, job = ctx.db.connection(), ctx.job
    source = source_row(conn, job.project_id, job.recap_project_id, item_id)
    root = Path(get_project(conn, job.project_id).root_path)
    video = resolve_project_path(root, source["rel_path"])
    ffmpeg, ffprobe = resolve_ffmpeg_tools(ctx.app.settings).require()
    probe = probe_media(ffprobe, video, ctx.run_subprocess)
    stream = select_dialogue_stream(probe)
    raw_language = source["source_language"] or (stream.language if stream else None) or ""
    language = LANGUAGE_ALIASES.get(raw_language.lower().split("-")[0])
    registry = ctx.app.model_registry
    backends = default_backend_registry()
    cues, models = [], []
    if stream and registry and (model_id := registry.default_model_id("asr")):
        try:
            model_dir = registry.require_installed(model_id)
            backend, _ = backends.load_asr(registry.get_spec(model_id), model_dir)
        except (ModelNotInstalled, BackendUnavailable):
            pass
        else:
            wav = extract_wav(
                ffmpeg, ctx.run_subprocess, video, ctx.work_dir / "speech.wav",
                audio_index=stream.audio_index, sample_rate=ASR_SAMPLE_RATE, channels=1,
                source_start_ms=stream.source_start_ms, source_duration_ms=probe.duration_ms,
            )
            cues, language = recognize_asr(
                backend, wav, language=language, cancel=ctx.cancel, duration_ms=probe.duration_ms,
            )
            models.append(backend.used)
    frames = sample_frames(video, ffmpeg, ctx.run_subprocess, probe.duration_ms)
    if not cues and registry and (model_id := registry.default_model_id("ocr")) and frames:
        try:
            model_dir = registry.require_installed(model_id)
            backend = backends.load_ocr(registry.get_spec(model_id), model_dir)
        except (ModelNotInstalled, BackendUnavailable):
            pass
        else:
            import numpy as np

            samples = [
                classify_ocr_result(t, backend.recognize(np.frombuffer(data, dtype=np.uint8).reshape(180, 320)))
                for t, data in frames
            ]
            cues = merge_ocr_samples(samples, fps=1, duration_ms=probe.duration_ms, merge_gap_ms=750)
            models.append(backend.used)
            language = None
    return analyze_cues(
        video, cues, frames=frames, duration_ms=probe.duration_ms, language=language, models=models,
    )

def optional_multimodal(ctx, connection_id, frames):
    """Submit sampled frames only for an explicitly media-capable connection.

    Missing connection, capability, frames, or provider support is an explicit no-op.
    """
    if not connection_id or not frames or not getattr(ctx, "app", None):
        return None
    try:
        from frameflow.ai.runtime import generate_turn
        from frameflow.api.routes.ai_connections import get_connection
        connection = get_connection(ctx.app, connection_id)
        if not connection.capabilities.get("media", False):
            return None
        import base64
        parts = [{"type": "text", "text": "Describe only these sampled video frames."}]
        parts.extend({"type": "image", "mime_type": "image/jpeg", "data_base64": base64.b64encode(data).decode("ascii")} for _, data in frames)
        turn = generate_turn(ctx.app, connection_id, [{"role": "user", "content": parts}], [])
        return getattr(turn, "request_id", None)
    except Exception:
        return None
