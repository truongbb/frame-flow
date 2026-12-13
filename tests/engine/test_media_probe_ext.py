import array
import subprocess
import wave
from pathlib import Path

import pytest
from frameflow.errors import ErrorCode, FfmpegUnavailable
from frameflow.media.audio import WavInfo, extract_wav, normalize_wav, wav_info
from frameflow.media.probe import (
    find_music_track,
    parse_ffprobe_json,
    probe_media,
    select_dialogue_stream,
)
from frameflow.media.tools import FfmpegTools, require_ffmpeg
from media_fixtures import make_clip, plain_run

FFPROBE_TRACKS = {
    "streams": [
        {
            "index": 0,
            "codec_type": "video",
            "codec_name": "h264",
            "width": 1920,
            "height": 1080,
            "pix_fmt": "yuv420p",
            "avg_frame_rate": "30000/1001",
            "start_time": "0.500000",
            "side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}],
        },
        {
            "index": 1,
            "codec_type": "audio",
            "codec_name": "aac",
            "sample_rate": "44100",
            "channels": 2,
            "duration": "10.010000",
            "start_time": "2.500000",
            "disposition": {"default": 1},
            "tags": {"language": "chi"},
        },
        {
            "index": 2,
            "codec_type": "audio",
            "codec_name": "aac",
            "sample_rate": "44100",
            "channels": 2,
            "disposition": {"default": 0},
            "tags": {"title": "BGM"},
        },
        {
            "index": 3,
            "codec_type": "subtitle",
            "codec_name": "mov_text",
            "tags": {"language": "chi"},
        },
        {"index": 4, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle"},
    ],
    "format": {"duration": "10.010000", "format_name": "mov,mp4,m4a,3gp,3g2,mj2"},
}


def test_parse_ffprobe_adds_audio_stream_details():
    a = parse_ffprobe_json(FFPROBE_TRACKS).audio
    assert [(s.audio_index, s.duration_ms, s.language, s.title, s.is_default) for s in a] == [
        (0, 10010, "chi", None, True),
        (1, None, None, "BGM", False),
    ]
    # Stream offset is relative to the selected video's start (source time zero).
    assert a[0].source_start_ms == 2000 and a[1].source_start_ms == 0


def test_parse_ffprobe_classifies_subtitle_streams():
    p = parse_ffprobe_json(FFPROBE_TRACKS)
    assert [(s.subtitle_index, s.codec_name, s.kind) for s in p.subtitle_streams] == [
        (0, "mov_text", "text"),
        (1, "hdmv_pgs_subtitle", "image"),
    ]
    assert p.subtitle_stream_count == 2 and (p.display_width, p.display_height) == (1080, 1920)


def test_find_music_track_requires_second_titled_audio_stream():
    p = parse_ffprobe_json(FFPROBE_TRACKS)
    assert find_music_track(p).audio_index == 1
    assert select_dialogue_stream(p, exclude_audio_index=1).audio_index == 0
    single = parse_ffprobe_json({**FFPROBE_TRACKS, "streams": FFPROBE_TRACKS["streams"][:2]})
    assert find_music_track(single) is None
    assert select_dialogue_stream(single).audio_index == 0


@pytest.mark.requires_ffmpeg
def test_probe_real_clip_in_unicode_quoted_path(ffmpeg_tools, project_root):
    clip = make_clip(ffmpeg_tools, project_root / "sources" / "bản gốc 'x'.mp4", duration_s=2.0)
    p = probe_media(ffmpeg_tools.ffprobe, clip, run=plain_run)
    assert abs(p.duration_ms - 2000) <= 50 and len(p.audio) == 1 and p.audio[0].sample_rate == 48000
    assert (p.display_width, p.display_height) == (320, 180)


@pytest.mark.requires_ffmpeg
def test_probe_rotated_clip_swaps_display_dimensions(ffmpeg_tools, tmp_path):
    p = probe_media(
        ffmpeg_tools.ffprobe, make_clip(ffmpeg_tools, tmp_path / "r.mp4", rotate=90), run=plain_run
    )
    assert (p.video.rotation, p.display_width, p.display_height) == (90, 180, 320)


@pytest.mark.requires_ffmpeg
def test_probe_muxed_text_subtitles_and_music_track(ffmpeg_tools, tmp_path):
    srt = "1\n00:00:00,200 --> 00:00:01,000\n你好\n\n"
    p = probe_media(
        ffmpeg_tools.ffprobe,
        make_clip(ffmpeg_tools, tmp_path / "s.mp4", srt=srt, music_track=True),
        run=plain_run,
    )
    assert [s.kind for s in p.subtitle_streams] == ["text"]
    assert find_music_track(p).audio_index == 1


def test_require_ffmpeg_raises_ffmpeg_unavailable():
    with pytest.raises(FfmpegUnavailable) as e:
        require_ffmpeg(FfmpegTools(ffmpeg=None, ffprobe=Path("/x/ffprobe")))
    assert e.value.code == ErrorCode.FFMPEG_UNAVAILABLE and e.value.status_code == 503


@pytest.mark.requires_ffmpeg
def test_normalize_wav_sets_exact_rate_and_frames(ffmpeg_tools, tmp_path):
    src = extract_wav(
        ffmpeg_tools.ffmpeg,
        plain_run,
        make_clip(ffmpeg_tools, tmp_path / "a.mp4", duration_s=1.0),
        tmp_path / "a.wav",
        audio_index=0,
        sample_rate=44100,
        channels=2,
    )
    info = normalize_wav(
        ffmpeg_tools.ffmpeg, plain_run, src, tmp_path / "n.wav", sample_rate=48000, frames=48123
    )
    assert info == WavInfo(sample_rate=48000, channels=2, frames=48123)


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize("offset_ms", [0, 500, -300])
def test_extract_wav_is_source_aligned_and_exact_length(ffmpeg_tools, tmp_path, offset_ms):
    clip = make_clip(ffmpeg_tools, tmp_path / "a.mp4", duration_s=1.5)
    out = extract_wav(
        ffmpeg_tools.ffmpeg,
        plain_run,
        clip,
        tmp_path / f"o{offset_ms}.wav",
        audio_index=0,
        sample_rate=16000,
        channels=1,
        source_start_ms=offset_ms,
        source_duration_ms=1500,
    )
    assert wav_info(out) == WavInfo(16000, 1, 24000)


@pytest.mark.requires_ffmpeg
def test_extract_wav_drops_pre_roll_for_negative_source_offset(ffmpeg_tools, tmp_path):
    # Selected audio starts at 0.5 s with a 0.5 s tone (pre-roll) and video at 1.0 s, while a
    # second audio track starts at 0 s so the file start time is 0: the audio frame aligned
    # with video zero must still be silent.
    clip = tmp_path / "preroll.mkv"
    subprocess.run(
        [
            str(ffmpeg_tools.ffmpeg),
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-itsoffset",
            "1.0",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=64x64:r=25:d=2",
            "-itsoffset",
            "0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=0.5,apad=whole_dur=2.5",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono:d=2.5",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-c:v",
            "libx264",
            "-c:a",
            "pcm_s16le",
            str(clip),
        ],
        check=True,
    )
    probe = probe_media(ffmpeg_tools.ffprobe, clip, run=plain_run)
    offset = probe.audio[0].source_start_ms
    assert offset == -500
    out = extract_wav(
        ffmpeg_tools.ffmpeg,
        plain_run,
        clip,
        tmp_path / "o.wav",
        audio_index=0,
        sample_rate=16000,
        channels=1,
        source_start_ms=offset,
        source_duration_ms=1000,
    )
    with wave.open(str(out), "rb") as w:
        head = array.array("h", w.readframes(4000))  # first 250 ms
    assert max(abs(s) for s in head) < 50
