"""Parse ffprobe JSON into the media facts FrameFlow relies on.

M3 extends these dataclasses additively (new fields with defaults); it does not
re-create them.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from frameflow.errors import MediaProbeFailed


@dataclass(frozen=True)
class VideoStreamInfo:
    index: int
    codec_name: str
    pix_fmt: str | None
    width: int
    height: int
    rotation: int  # 0, 90, 180 or 270
    frame_rate: float | None
    # Stream duration is optional because some containers omit it.
    duration_ms: int | None = None


@dataclass(frozen=True)
class AudioStreamInfo:
    index: int
    codec_name: str
    sample_rate: int | None
    channels: int | None
    # M3 additions (defaults keep M2 constructors valid)
    audio_index: int = 0  # ordinal among audio streams (ffmpeg 0:a:<n>)
    duration_ms: int | None = None
    source_start_ms: int = 0  # signed offset from the selected video start (source time zero)
    language: str | None = None
    title: str | None = None
    is_default: bool = False


TEXT_SUBTITLE_CODECS = frozenset({"subrip", "ass", "ssa", "mov_text", "webvtt", "text"})
IMAGE_SUBTITLE_CODECS = frozenset({"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"})
MUSIC_TITLE = re.compile(r"(?i)music|bgm|instrumental|accompaniment|伴奏|背景音乐|配乐")


@dataclass(frozen=True)
class SubtitleStreamInfo:
    index: int
    subtitle_index: int  # ordinal among subtitle streams (ffmpeg 0:s:<n>)
    codec_name: str
    language: str | None
    title: str | None
    kind: Literal["text", "image", "unknown"]


@dataclass(frozen=True)
class MediaProbe:
    format_names: tuple[str, ...]
    duration_ms: int
    video: VideoStreamInfo | None
    audio: tuple[AudioStreamInfo, ...]
    subtitle_stream_count: int
    subtitle_streams: tuple[SubtitleStreamInfo, ...] = ()

    @property
    def display_width(self) -> int | None:
        if self.video is None:
            return None
        return self.video.height if self.video.rotation in (90, 270) else self.video.width

    @property
    def display_height(self) -> int | None:
        if self.video is None:
            return None
        return self.video.width if self.video.rotation in (90, 270) else self.video.height


def _int(value: object) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _rotation(stream: Mapping[str, object]) -> int:
    raw: int | None = None
    side = stream.get("side_data_list")
    if isinstance(side, list):
        for item in side:
            if isinstance(item, dict) and "rotation" in item:
                value = _int(item.get("rotation"))
                if value is not None:
                    # Display-matrix rotation is counter-clockwise; ffmpeg applies -rotation.
                    raw = (-value) % 360
                    break
    if raw is None:
        tags = stream.get("tags")
        if isinstance(tags, dict) and "rotate" in tags:
            value = _int(tags.get("rotate"))
            raw = value % 360 if value is not None else None
    if raw is None:
        return 0
    return (round(raw / 90) * 90) % 360


def _seconds_ms(value: object) -> int | None:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return int((d * 1000).quantize(Decimal(1), ROUND_HALF_UP))


def _tags(stream: Mapping[str, object]) -> dict[str, str]:
    tags = stream.get("tags")
    return {str(k).lower(): str(v) for k, v in tags.items()} if isinstance(tags, dict) else {}


def _frame_rate(value: object) -> float | None:
    if not isinstance(value, str) or "/" not in value:
        return None
    num, _, den = value.partition("/")
    n, d = _int(num), _int(den)
    if n is None or d is None or d == 0 or n <= 0:
        return None
    return n / d


def parse_ffprobe_json(data: Mapping[str, object]) -> MediaProbe:
    fmt = data.get("format")
    if not isinstance(fmt, dict):
        raise MediaProbeFailed("ffprobe returned no format information")
    try:
        duration = Decimal(str(fmt.get("duration")))
    except (InvalidOperation, ValueError):
        raise MediaProbeFailed("Media duration is missing or invalid") from None
    if not duration.is_finite() or duration < 0:
        raise MediaProbeFailed("Media duration is missing or invalid")
    duration_ms = int((duration * 1000).quantize(Decimal(1), ROUND_HALF_UP))
    streams = data.get("streams")
    streams = streams if isinstance(streams, list) else []
    video: VideoStreamInfo | None = None
    video_start_ms = 0
    raw_audio: list[tuple[dict[str, object], int]] = []
    subtitles: list[SubtitleStreamInfo] = []
    for s in streams:
        if not isinstance(s, dict):
            continue
        kind = s.get("codec_type")
        disposition = s.get("disposition")
        attached = isinstance(disposition, dict) and _int(disposition.get("attached_pic")) == 1
        index = _int(s.get("index"))
        if index is None:
            continue
        if kind == "video" and video is None and not attached:
            width, height = _int(s.get("width")), _int(s.get("height"))
            if not width or not height:
                continue
            pix = s.get("pix_fmt")
            video = VideoStreamInfo(
                index=index,
                codec_name=str(s.get("codec_name") or "unknown"),
                pix_fmt=str(pix) if isinstance(pix, str) else None,
                width=width,
                height=height,
                rotation=_rotation(s),
                frame_rate=_frame_rate(s.get("avg_frame_rate")),
                duration_ms=_seconds_ms(s.get("duration")),
            )
            video_start_ms = _seconds_ms(s.get("start_time")) or 0
        elif kind == "audio":
            raw_audio.append((s, index))
        elif kind == "subtitle":
            codec = str(s.get("codec_name") or "unknown")
            tags = _tags(s)
            subtitles.append(
                SubtitleStreamInfo(
                    index=index,
                    subtitle_index=len(subtitles),
                    codec_name=codec,
                    language=tags.get("language"),
                    title=tags.get("title"),
                    kind="text"
                    if codec in TEXT_SUBTITLE_CODECS
                    else "image"
                    if codec in IMAGE_SUBTITLE_CODECS
                    else "unknown",
                )
            )
    if video is None:
        video_start_ms = _seconds_ms(fmt.get("start_time")) or 0
    audio: list[AudioStreamInfo] = []
    for ordinal, (s, index) in enumerate(raw_audio):
        tags = _tags(s)
        disposition = s.get("disposition")
        start = _seconds_ms(s.get("start_time"))
        audio.append(
            AudioStreamInfo(
                index=index,
                codec_name=str(s.get("codec_name") or "unknown"),
                sample_rate=_int(s.get("sample_rate")),
                channels=_int(s.get("channels")),
                audio_index=ordinal,
                duration_ms=_seconds_ms(s.get("duration")),
                source_start_ms=(start - video_start_ms) if start is not None else 0,
                language=tags.get("language"),
                title=tags.get("title") or tags.get("handler_name"),
                is_default=isinstance(disposition, dict) and _int(disposition.get("default")) == 1,
            )
        )
    names = str(fmt.get("format_name") or "")
    return MediaProbe(
        format_names=tuple(n for n in names.split(",") if n),
        duration_ms=duration_ms,
        video=video,
        audio=tuple(audio),
        subtitle_stream_count=len(subtitles),
        subtitle_streams=tuple(subtitles),
    )


def probe_media(
    ffprobe: Path,
    path: Path,
    run: Callable[..., subprocess.CompletedProcess[bytes]],
) -> MediaProbe:
    argv = [
        str(ffprobe),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "--",
        str(path),
    ]
    cp = run(argv, timeout_s=60)
    if cp.returncode != 0:
        raise MediaProbeFailed("ffprobe could not read the media file")
    try:
        data = json.loads(cp.stdout.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        raise MediaProbeFailed("ffprobe returned invalid output") from None
    if not isinstance(data, dict):
        raise MediaProbeFailed("ffprobe returned invalid output")
    return parse_ffprobe_json(data)


def find_music_track(probe: MediaProbe) -> AudioStreamInfo | None:
    """An existing background-music stream: only with 2+ audio streams and a music title."""
    if len(probe.audio) < 2:
        return None
    return next((a for a in probe.audio if a.title and MUSIC_TITLE.search(a.title)), None)


def select_dialogue_stream(
    probe: MediaProbe, *, exclude_audio_index: int | None = None
) -> AudioStreamInfo | None:
    candidates = [a for a in probe.audio if a.audio_index != exclude_audio_index]
    return next((a for a in candidates if a.is_default), candidates[0] if candidates else None)
