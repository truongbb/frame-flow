from __future__ import annotations

from base64 import b64encode
from dataclasses import asdict, dataclass, replace
from io import BytesIO
from pathlib import Path
from sqlite3 import Connection, Row
from typing import TYPE_CHECKING, Any, cast

from frameflow.db.repositories.projects import get_project, require
from frameflow.domain.hashing import sha256_json
from frameflow.errors import (
    BackendUnavailable,
    ErrorCode,
    FrameFlowError,
    ModelNotInstalled,
    NotFound,
)
from frameflow.jobs.handlers import CancelToken
from frameflow.media.audio import extract_wav
from frameflow.media.extraction.asr import ASR_SAMPLE_RATE, validate_asr_cues
from frameflow.media.extraction.backends import AsrBackend, UsedModel, default_backend_registry
from frameflow.media.extraction.cues import Cue
from frameflow.media.extraction.ocr import classify_ocr_result, merge_ocr_samples
from frameflow.media.probe import probe_media, select_dialogue_stream
from frameflow.media.tools import resolve_ffmpeg_tools
from frameflow.security.paths import resolve_project_path

from .language import detect_source_language
from .scenes import HEIGHT, WIDTH, Scene, build_scene_map, sample_frames

if TYPE_CHECKING:
    from frameflow.jobs.recap_worker import RecapContext

LANGUAGE_ALIASES = {
    "ja": "ja",
    "jpn": "ja",
    "ko": "ko",
    "kor": "ko",
    "zh": "zh",
    "zho": "zh",
    "chi": "zh",
    "vi": "vi",
    "vie": "vi",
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
    provider_request_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def analyze_cues(
    video_path: Path | str,
    cues: list[Cue],
    *,
    frames: tuple[tuple[int, bytes], ...] | list[tuple[int, bytes]] = (),
    duration_ms: int | None = None,
    language: str | None = None,
    models: tuple[UsedModel, ...] | list[UsedModel] = (),
) -> UnderstandingResult:
    cues = sorted(cues, key=lambda cue: cue.start_ms)
    language = language or (
        detect_source_language(" ".join(c.text for c in cues)) if cues else "und"
    )
    scenes = build_scene_map(video_path, cues, frames=frames, duration_ms=duration_ms)
    error = (
        "recap_no_transcript"
        if not cues
        else "recap_low_scene_confidence"
        if not scenes or min(s.confidence for s in scenes) < 0.6
        else None
    )
    digest = sha256_json(
        {"algorithm": 1, "language": language, "models": [asdict(m) for m in models]}
    )
    return UnderstandingResult(
        cues,
        language,
        scenes,
        "needs_review" if error else "complete",
        "+".join(model.model_id for model in models) or "local",
        digest,
        error_code=error,
    )


def recognize_asr(
    backend: AsrBackend, wav: Path, *, language: str | None, cancel: CancelToken, duration_ms: int
) -> tuple[list[Cue], str | None]:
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


def source_row(conn: Connection, project_id: str, recap_id: str, item_id: str) -> Row:
    row = conn.execute(
        """SELECT i.source_language,a.rel_path,a.sha256 FROM recap_items i
        JOIN recap_artifacts a ON a.id=i.source_artifact_id AND a.item_id=i.id
        WHERE i.id=? AND i.recap_project_id=? AND a.recap_project_id=?
          AND a.project_id=? AND a.status='ready' AND a.kind='video'""",
        (item_id, recap_id, recap_id, project_id),
    ).fetchone()
    if row is None:
        raise NotFound("Imported recap video not found")
    return cast(Row, row)


def understand_item(
    ctx: RecapContext, item_id: str, *, connection_id: str | None = None
) -> UnderstandingResult:
    conn, job = ctx.db.connection(), ctx.job
    source = source_row(conn, job.project_id, job.recap_project_id, item_id)
    assert ctx.app is not None
    root = Path(require(get_project(conn, job.project_id)).root_path)
    video = resolve_project_path(root, source["rel_path"])
    ffmpeg, ffprobe = resolve_ffmpeg_tools(ctx.app.settings).require()
    probe = probe_media(ffprobe, video, ctx.run_subprocess)
    stream = select_dialogue_stream(probe)
    raw_language = source["source_language"] or (stream.language if stream else None) or ""
    language = LANGUAGE_ALIASES.get(raw_language.lower().split("-")[0])
    registry = ctx.app.model_registry
    backends = default_backend_registry()
    cues: list[Cue] = []
    models: list[UsedModel] = []
    if stream and registry and (model_id := registry.default_model_id("asr")):
        try:
            model_dir = registry.require_installed(model_id)
            backend, _ = backends.load_asr(registry.get_spec(model_id), model_dir)
        except (ModelNotInstalled, BackendUnavailable):
            pass
        else:
            wav = extract_wav(
                ffmpeg,
                ctx.run_subprocess,
                video,
                ctx.work_dir / "speech.wav",
                audio_index=stream.audio_index,
                sample_rate=ASR_SAMPLE_RATE,
                channels=1,
                source_start_ms=stream.source_start_ms,
                source_duration_ms=probe.duration_ms,
            )
            cues, language = recognize_asr(
                backend,
                wav,
                language=language,
                cancel=ctx.cancel,
                duration_ms=probe.duration_ms,
            )
            models.append(backend.used)
    frames = sample_frames(video, ffmpeg, ctx.run_subprocess, probe.duration_ms)
    if not cues and registry and (model_id := registry.default_model_id("ocr")) and frames:
        try:
            model_dir = registry.require_installed(model_id)
            ocr_backend = backends.load_ocr(registry.get_spec(model_id), model_dir)
        except (ModelNotInstalled, BackendUnavailable):
            pass
        else:
            import numpy as np

            samples = [
                classify_ocr_result(
                    t,
                    ocr_backend.recognize(
                        np.frombuffer(data, dtype=np.uint8).reshape(HEIGHT, WIDTH)
                    ),
                )
                for t, data in frames
            ]
            cues = merge_ocr_samples(
                samples, fps=1, duration_ms=probe.duration_ms, merge_gap_ms=750
            )
            models.append(ocr_backend.used)
            language = None
    result = analyze_cues(
        video,
        cues,
        frames=frames,
        duration_ms=probe.duration_ms,
        language=language,
        models=models,
    )
    if not connection_id or not frames:
        return result
    ctx.cancel.raise_if_cancelled()
    try:
        request_ref = optional_multimodal(ctx, connection_id, frames)
    except MultimodalProviderError as exc:
        return replace(
            result,
            status="needs_review",
            error_code=exc.code,
            provider_request_id=exc.request_ref,
        )
    return replace(result, provider_request_id=request_ref)


class MultimodalProviderError(RuntimeError):
    """Expose a safe review code and a local correlation hash only."""

    def __init__(self, code: str, request_ref: str):
        super().__init__(code)
        self.code = code
        self.request_ref = request_ref


def optional_multimodal(
    ctx: RecapContext, connection_id: str, frames: list[tuple[int, bytes]]
) -> str | None:
    """Send a bounded sample only after an explicit positive image probe."""
    if not connection_id or not frames or ctx.app is None:
        return None
    from frameflow.ai.connections import get_connection
    from frameflow.ai.runtime import generate_turn

    try:
        connection = get_connection(ctx.app, connection_id)
    except NotFound:
        return None
    if getattr(connection, "enabled", True) is False:
        return None  # a turned-off connection is not used for the optional image pass
    if connection.capabilities.get("image") is not True:
        return None

    from PIL import Image

    # Use an evenly spaced subset to keep inline evidence bounded for long videos.
    limit = 12
    if len(frames) > limit:
        frames = [frames[i * (len(frames) - 1) // (limit - 1)] for i in range(limit)]
    parts = [{"type": "text", "text": "Describe only these sampled video frames."}]
    for _, data in frames:
        encoded = BytesIO()
        with Image.frombytes("L", (WIDTH, HEIGHT), data) as image:
            image.save(encoded, format="PNG")
        parts.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data_base64": b64encode(encoded.getvalue()).decode("ascii"),
            }
        )
    messages: list[dict[str, Any]] = [{"role": "user", "content": parts}]
    # AITurn has no remote request ID. Hash the versioned request locally.
    revision = connection.revision
    request_ref = sha256_json(
        {
            "connection_id": connection_id,
            "revision": revision,
            "messages": messages,
        }
    )
    try:
        turn = generate_turn(
            ctx.app, connection_id, messages, tools=[], expected_revision=revision, timeout_s=300
        )
    except FrameFlowError as exc:
        code = (
            "unknown_provider_outcome"
            if exc.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN
            else "multimodal_provider_failed"
        )
        raise MultimodalProviderError(code, request_ref) from None
    if turn.tool_calls:
        raise MultimodalProviderError("multimodal_provider_failed", request_ref)
    return request_ref
