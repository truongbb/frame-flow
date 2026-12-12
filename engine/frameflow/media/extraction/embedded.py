"""Embedded text subtitle tracks (exact text, no model)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace

from frameflow.errors import ErrorCode, MediaTranscodeFailed
from frameflow.media.extraction.cues import Cue, clean_text
from frameflow.media.extraction.modes import ModeEnv, ModeOutcome
from frameflow.media.probe import MediaProbe, SubtitleStreamInfo

CHINESE_LANGUAGES = frozenset({"chi", "zho", "zh", "cmn", "chs", "cht", "yue"})
_TIME = re.compile(
    r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})"
)
_TAG = re.compile(r"<[^>]*>")
_OVERRIDE = re.compile(r"\{\\[^}]*\}")


def _ms(h: str, m: str, s: str, frac: str) -> int:
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(frac.ljust(3, "0"))


def parse_srt(text: str) -> list[Cue]:
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip("\n").split("\n")
        for i, line in enumerate(lines):
            match = _TIME.search(line)
            if match is None:
                continue
            g = match.groups()
            start, end = _ms(*g[:4]), _ms(*g[4:])
            body = "\n".join(lines[i + 1 :])
            body = clean_text(_OVERRIDE.sub("", _TAG.sub("", body)))
            if body and end > start:
                cues.append(Cue(start, end, body))
            break
    return cues


def merge_overlapping_cues(cues: Sequence[Cue]) -> tuple[list[Cue], bool]:
    ordered = sorted(cues, key=lambda c: (c.start_ms, c.end_ms))
    out: list[Cue] = []
    merged = False
    for cue in ordered:
        if out and cue.start_ms < out[-1].end_ms:
            last = out[-1]
            out[-1] = replace(
                last, end_ms=max(last.end_ms, cue.end_ms), text=f"{last.text}\n{cue.text}"
            )
            merged = True
        else:
            out.append(cue)
    return out, merged


def choose_subtitle_stream(probe: MediaProbe) -> SubtitleStreamInfo | None:
    text = [s for s in probe.subtitle_streams if s.kind == "text"]
    for stream in text:
        if (stream.language or "").lower() in CHINESE_LANGUAGES:
            return stream
    return text[0] if text else None


def run_embedded(env: ModeEnv) -> ModeOutcome:
    streams = env.probe.subtitle_streams
    if not streams:
        return ModeOutcome("no_content", (), warnings=("no_subtitle_stream",))
    stream = choose_subtitle_stream(env.probe)
    if stream is None:
        return ModeOutcome(
            "unsupported",
            (),
            error_code=ErrorCode.IMAGE_SUBTITLES_UNSUPPORTED,
            warnings=("use_ocr_mode",),
        )
    warnings: list[str] = []
    if sum(1 for s in streams if s.kind == "text") > 1:
        warnings.append("multiple_subtitle_streams")
    env.work_dir.mkdir(parents=True, exist_ok=True)
    out = env.work_dir / "embedded.srt"
    argv = [
        str(env.ffmpeg),
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(env.source_path),
        "-map",
        f"0:s:{stream.subtitle_index}",
        "-c:s",
        "srt",
        "-y",
        str(out),
    ]
    env.cancel.raise_if_cancelled()
    cp = env.run(argv, timeout_s=300, cancel=env.cancel)
    if cp.returncode != 0 or not out.is_file():
        raise MediaTranscodeFailed("Subtitle extraction failed")
    cues = parse_srt(out.read_bytes().decode("utf-8", "replace"))
    cues, merged = merge_overlapping_cues(cues)
    if merged:
        warnings.append("merged_overlapping_cues")
    env.progress(1.0, "Subtitles read")
    if not cues:
        return ModeOutcome("no_content", (), warnings=(*warnings, "no_subtitle_text"))
    return ModeOutcome("complete", tuple(cues), warnings=tuple(warnings))
