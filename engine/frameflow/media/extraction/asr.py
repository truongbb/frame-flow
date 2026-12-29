"""Speech recognition mode: source-aligned 16 kHz mono audio -> validated cues."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from frameflow.errors import AsrTimestampsInvalid, ErrorCode
from frameflow.media.audio import extract_wav
from frameflow.media.extraction.backends import LANGUAGE, AsrCue
from frameflow.media.extraction.cues import Cue, clean_text
from frameflow.media.extraction.modes import ModeEnv, ModeOutcome
from frameflow.media.probe import select_dialogue_stream

ASR_SAMPLE_RATE = 16000
MAX_CUE_MS = 30_000


def validate_asr_cues(
    cues: Sequence[AsrCue], *, duration_ms: int | None
) -> tuple[list[Cue], list[str]]:
    for cue in cues:
        if cue.start_ms < 0 or cue.end_ms <= cue.start_ms:
            raise AsrTimestampsInvalid()
    warnings: list[str] = []
    out: list[Cue] = []
    for cue in sorted(cues, key=lambda c: (c.start_ms, c.end_ms)):
        text = clean_text(cue.text)
        if not text:
            continue
        start, end = cue.start_ms, cue.end_ms
        if duration_ms is not None:
            if start >= duration_ms:
                continue
            end = min(end, duration_ms)
        if out and start < out[-1].end_ms:
            start = out[-1].end_ms
            if start >= end:
                if "dropped_overlapping_cue" not in warnings:
                    warnings.append("dropped_overlapping_cue")
                continue
        confidence = None if cue.confidence is None else min(1.0, max(0.0, cue.confidence))
        flags = ("long_cue",) if end - start > MAX_CUE_MS else ()
        out.append(Cue(start, end, text, confidence, flags))
    return out, warnings


def prepare_asr_audio(env: ModeEnv) -> Path | None:
    """Mono 16 kHz PCM in source time; None when there is no dialogue audio."""
    inp = env.input
    dest = env.work_dir / "asr_input.wav"
    env.work_dir.mkdir(parents=True, exist_ok=True)
    duration = env.probe.duration_ms or None
    if inp.asr_input_kind == "vocals":
        if env.asr_input_path is None:
            raise RuntimeError("Vocals input is pinned but no path was given")
        # Separation already aligned the stem to source time zero.
        src, index, offset = env.asr_input_path, 0, 0
    else:
        if inp.asr_audio_index is not None:
            index, offset = inp.asr_audio_index, inp.asr_source_start_ms
        else:  # direct callers without resolution: choose from this pinned file's probe
            stream = select_dialogue_stream(env.probe)
            if stream is None:
                return None
            index, offset = stream.audio_index, stream.source_start_ms
        if not env.probe.audio:
            return None
        src = env.source_path
    env.cancel.raise_if_cancelled()
    return extract_wav(
        env.ffmpeg,
        env.run,
        src,
        dest,
        audio_index=index,
        sample_rate=ASR_SAMPLE_RATE,
        channels=1,
        source_start_ms=offset,
        source_duration_ms=duration,
    )


def asr_input_label(env: ModeEnv) -> str:
    return "vocals" if env.input.asr_input_kind == "vocals" else "source"


def transcribe(
    env: ModeEnv, wav: Path, *, language: str | None = LANGUAGE
) -> tuple[list[Cue], list[str]]:
    if env.asr is None:
        raise RuntimeError("ASR mode needs an ASR backend")
    # Named before the first segment, which can take minutes on a slow computer.
    env.progress(0.0, "Recognising speech")
    device = env.asr.used.device
    raw = env.asr.transcribe(
        wav,
        language=language,
        cancel=env.cancel,
        progress=lambda f: env.progress(f, "Recognising speech"),
    )
    cues, warnings = validate_asr_cues(raw, duration_ms=env.probe.duration_ms or None)
    if device == "cuda" and env.asr.used.device == "cpu":
        warnings.insert(0, "cuda_fallback_cpu")
    return cues, warnings


def run_asr(env: ModeEnv, *, load_warnings: Sequence[str] = ()) -> ModeOutcome:
    if env.input.asr_input_kind != "vocals" and not env.probe.audio:
        return ModeOutcome("unsupported", (), error_code=ErrorCode.NO_AUDIO_STREAM)
    wav = prepare_asr_audio(env)
    if wav is None:
        return ModeOutcome("unsupported", (), error_code=ErrorCode.NO_AUDIO_STREAM)
    cues, warnings = transcribe(env, wav)
    assert env.asr is not None
    models, label = (env.asr.used,), asr_input_label(env)
    all_warnings = (*load_warnings, *warnings)
    if not cues:
        return ModeOutcome(
            "no_content",
            (),
            warnings=(*all_warnings, "no_speech_found"),
            models=models,
            asr_input=label,
        )
    return ModeOutcome(
        "complete", tuple(cues), warnings=all_warnings, models=models, asr_input=label
    )


__all__ = [
    "ASR_SAMPLE_RATE",
    "MAX_CUE_MS",
    "asr_input_label",
    "prepare_asr_audio",
    "run_asr",
    "transcribe",
    "validate_asr_cues",
]
