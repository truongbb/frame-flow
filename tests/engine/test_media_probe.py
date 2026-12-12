import os
import stat
import sys

import pytest
from frameflow.config import SidecarSettings
from frameflow.errors import MediaProbeFailed, ToolNotInstalled
from frameflow.media.probe import parse_ffprobe_json, probe_media
from frameflow.media.tools import FfmpegTools, resolve_ffmpeg_tools
from media_helpers import plain_run


def probe_json(duration="2.000000", video=None, extra_streams=(), audio=True):
    v = {
        "index": 0,
        "codec_type": "video",
        "codec_name": "h264",
        "pix_fmt": "yuv420p",
        "width": 320,
        "height": 240,
        "avg_frame_rate": "25/1",
    }
    v.update(video or {})
    streams = [v]
    if audio:
        streams.append(
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "aac",
                "sample_rate": "48000",
                "channels": 2,
            }
        )
    streams.extend(extra_streams)
    fmt = {"format_name": "mov,mp4,m4a,3gp,3g2,mj2"}
    if duration is not None:
        fmt["duration"] = duration
    return {"format": fmt, "streams": streams}


def test_parse_rotated_portrait_swaps_display_dims():
    p = parse_ffprobe_json(
        probe_json(video={"width": 1920, "height": 1080, "side_data_list": [{"rotation": -90}]})
    )
    assert p.video.rotation == 90 and (p.display_width, p.display_height) == (1080, 1920)


def test_parse_rotate_tag_fallback():
    p = parse_ffprobe_json(probe_json(video={"tags": {"rotate": "270"}}))
    assert p.video.rotation == 270 and (p.display_width, p.display_height) == (240, 320)


def test_parse_duration_rounds_half_up_and_frame_rate_fraction():
    p = parse_ffprobe_json(probe_json(duration="12.3455", video={"avg_frame_rate": "30000/1001"}))
    assert p.duration_ms == 12346 and p.video.frame_rate == pytest.approx(29.97, abs=0.01)
    assert parse_ffprobe_json(probe_json(video={"avg_frame_rate": "0/0"})).video.frame_rate is None


def test_parse_ignores_attached_picture_and_counts_subtitles():
    art = {
        "index": 0,
        "codec_type": "video",
        "codec_name": "mjpeg",
        "width": 600,
        "height": 600,
        "disposition": {"attached_pic": 1},
    }
    data = probe_json(video={"index": 2}, extra_streams=[{"index": 3, "codec_type": "subtitle"}])
    data["streams"].insert(0, art)
    p = parse_ffprobe_json(data)
    assert p.video.index == 2 and p.video.codec_name == "h264" and p.subtitle_stream_count == 1
    assert [a.index for a in p.audio] == [1]


def test_parse_without_video_stream_has_video_none():
    data = probe_json()
    data["streams"] = data["streams"][1:]
    p = parse_ffprobe_json(data)
    assert p.video is None and p.display_width is None and len(p.audio) == 1


@pytest.mark.parametrize("duration", [None, "N/A", "-1"])
def test_parse_missing_duration_raises_media_probe_failed(duration):
    with pytest.raises(MediaProbeFailed):
        parse_ffprobe_json(probe_json(duration=duration))


def _fake_exe(path):
    path.write_text("#!/bin/sh\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def test_resolve_ffmpeg_tools_prefers_configured_dir(tmp_path, app_data_dir):
    exe = ".exe" if sys.platform == "win32" else ""
    _fake_exe(tmp_path / f"ffmpeg{exe}")
    settings = SidecarSettings(
        app_data_dir=app_data_dir, api_token="x" * 40, allowed_origins=(), ffmpeg_dir=tmp_path
    )
    tools = resolve_ffmpeg_tools(settings)
    assert tools.ffmpeg == tmp_path / f"ffmpeg{exe}" and tools.ffprobe is None
    with pytest.raises(ToolNotInstalled):
        tools.require()


def test_resolve_ffmpeg_tools_uses_path_when_unconfigured(app_data_dir, monkeypatch, tmp_path):
    _fake_exe(tmp_path / "ffmpeg")
    _fake_exe(tmp_path / "ffprobe")
    monkeypatch.setenv("PATH", str(tmp_path))
    if sys.platform == "win32":
        pytest.skip("PATH lookup uses .exe names on Windows")
    settings = SidecarSettings(app_data_dir=app_data_dir, api_token="x" * 40, allowed_origins=())
    assert resolve_ffmpeg_tools(settings) == FfmpegTools(tmp_path / "ffmpeg", tmp_path / "ffprobe")


@pytest.mark.requires_ffmpeg
def test_probe_media_on_synthetic_clip(synthetic_media, ffmpeg_tools):
    p = probe_media(ffmpeg_tools.ffprobe, synthetic_media["h264_mp4"], run=plain_run)
    assert p.video.codec_name == "h264" and p.video.pix_fmt == "yuv420p"
    assert (p.display_width, p.display_height) == (320, 240)
    assert abs(p.duration_ms - 2000) <= 50 and p.audio[0].codec_name == "aac"


@pytest.mark.requires_ffmpeg
def test_probe_media_on_corrupt_file_raises(tmp_path, ffmpeg_tools):
    bad = tmp_path / "Thư mục" / "bad file.mp4"
    bad.parent.mkdir()
    bad.write_bytes(b"not media")
    with pytest.raises(MediaProbeFailed) as e:
        probe_media(ffmpeg_tools.ffprobe, bad, run=plain_run)
    assert str(bad) not in e.value.message
    assert os.path.exists(bad)
