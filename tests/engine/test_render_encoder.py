import sys
from pathlib import Path

import pytest
from frameflow.domain.render import OutputSettings, default_render_spec_value
from frameflow.errors import EncoderUnavailable, FfmpegUnavailable
from frameflow.media.render import encoder as encoder_module
from frameflow.media.render.encoder import (
    EncoderChoice,
    default_encoder_candidates,
    encoder_args,
    ffmpeg_version,
    select_encoder,
)
from frameflow.media.tools import FfmpegTools


def test_ffmpeg_version_requires_tools():
    with pytest.raises(FfmpegUnavailable) as e:
        ffmpeg_version(FfmpegTools(ffmpeg=None, ffprobe=None))
    assert e.value.code == "FFMPEG_UNAVAILABLE" and e.value.status_code == 503


@pytest.mark.requires_ffmpeg
def test_ffmpeg_version_parses_major(ffmpeg_tools):
    version = ffmpeg_version(ffmpeg_tools)
    major, minor = version.split(".")
    assert int(major) >= 7 and minor.isdigit()


def test_ffmpeg_version_rejects_old_major(tmp_path, monkeypatch):
    exe = tmp_path / "ffmpeg"
    exe.write_bytes(b"")

    class CP:
        returncode = 0
        stdout = b"ffmpeg version 6.1.1 Copyright (c) 2000-2023"

    monkeypatch.setattr(encoder_module, "_run", lambda argv, timeout_s=None: CP())
    with pytest.raises(FfmpegUnavailable):
        ffmpeg_version(FfmpegTools(ffmpeg=exe, ffprobe=exe))


def test_default_encoder_candidates_per_platform():
    assert default_encoder_candidates("darwin") == ("h264_videotoolbox", "libx264")
    assert default_encoder_candidates("win32") == ("h264_nvenc", "libx264")
    assert default_encoder_candidates("linux") == ("libx264",)


@pytest.mark.requires_ffmpeg
def test_select_encoder_skips_listed_but_failing_encoder(ffmpeg_tools, tmp_path, monkeypatch):
    monkeypatch.delenv("FRAMEFLOW_RENDER_ENCODER", raising=False)
    choice = select_encoder(ffmpeg_tools, tmp_path, candidates=("h264_nonexistent", "libx264"))
    assert choice == EncoderChoice("libx264", False)
    assert not list(tmp_path.glob("encprobe-*"))


@pytest.mark.requires_ffmpeg
@pytest.mark.skipif(sys.platform != "darwin", reason="NVENC is absent on macOS hosts")
def test_select_encoder_rejects_known_encoder_failing_real_probe(
    ffmpeg_tools, tmp_path, monkeypatch
):
    monkeypatch.delenv("FRAMEFLOW_RENDER_ENCODER", raising=False)
    assert select_encoder(ffmpeg_tools, tmp_path, candidates=("h264_nvenc", "libx264")) == (
        EncoderChoice("libx264", False)
    )


@pytest.mark.requires_ffmpeg
def test_select_encoder_raises_when_none_work(ffmpeg_tools, tmp_path, monkeypatch):
    monkeypatch.delenv("FRAMEFLOW_RENDER_ENCODER", raising=False)
    with pytest.raises(EncoderUnavailable) as e:
        select_encoder(ffmpeg_tools, tmp_path, candidates=("h264_nonexistent",))
    assert e.value.code == "ENCODER_UNAVAILABLE" and e.value.status_code == 503


def test_select_encoder_without_tools_is_ffmpeg_unavailable(tmp_path):
    with pytest.raises(FfmpegUnavailable):
        select_encoder(FfmpegTools(None, None), tmp_path, candidates=("libx264",))


def test_select_encoder_env_override(monkeypatch, tmp_path):
    probed: list[str] = []

    def fake_probe(ffmpeg, ffprobe, name, work_dir):
        probed.append(name)
        return True

    monkeypatch.setattr(encoder_module, "_probe_encoder", fake_probe)
    monkeypatch.setenv("FRAMEFLOW_RENDER_ENCODER", "libx264")
    tools = FfmpegTools(Path("ffmpeg"), Path("ffprobe"))
    assert select_encoder(tools, tmp_path) == EncoderChoice("libx264", False)
    assert select_encoder(tools, tmp_path, candidates=("h264_videotoolbox",)).name == "libx264"
    assert probed == ["libx264", "libx264"]


def test_select_encoder_first_passing_candidate_wins_and_marks_hardware(monkeypatch, tmp_path):
    monkeypatch.delenv("FRAMEFLOW_RENDER_ENCODER", raising=False)
    monkeypatch.setattr(encoder_module, "_probe_encoder", lambda f, p, name, w: True)
    tools = FfmpegTools(Path("ffmpeg"), Path("ffprobe"))
    assert select_encoder(tools, tmp_path, candidates=("h264_videotoolbox", "libx264")) == (
        EncoderChoice("h264_videotoolbox", True)
    )


def test_encoder_args_preview_is_faster_and_bitrate_honored():
    out = default_render_spec_value().output
    assert encoder_args(EncoderChoice("libx264", False), out, preview=True)[:4] == [
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
    ]
    assert "-b:v" in encoder_args(EncoderChoice("h264_videotoolbox", True), out, preview=False)
    assert encoder_args(EncoderChoice("libx264", False), out, preview=False)[-2:] == [
        "-pix_fmt",
        "yuv420p",
    ]


@pytest.mark.parametrize(
    "quality,cpu,nvenc,vt_kbps",
    [
        ("fast", "veryfast", "p3", "4000k"),
        ("balanced", "medium", "p5", "6000k"),
        ("quality", "slow", "p7", "10000k"),
    ],
)
def test_encoder_args_map_quality_labels(quality, cpu, nvenc, vt_kbps):
    out = OutputSettings(quality_preset=quality)
    x264 = encoder_args(EncoderChoice("libx264", False), out, preview=False)
    assert x264 == ["-c:v", "libx264", "-preset", cpu, "-crf", "20", "-pix_fmt", "yuv420p"]
    nv = encoder_args(EncoderChoice("h264_nvenc", True), out, preview=False)
    assert nv[nv.index("-preset") + 1] == nvenc and quality not in nv
    vt = encoder_args(EncoderChoice("h264_videotoolbox", True), out, preview=False)
    assert vt[vt.index("-b:v") + 1] == vt_kbps


def test_encoder_args_configured_bitrate_replaces_crf_and_preview_bitrate():
    out = OutputSettings(video_bitrate_kbps=3000)
    x264 = encoder_args(EncoderChoice("libx264", False), out, preview=False)
    assert x264[x264.index("-b:v") + 1] == "3000k" and "-crf" not in x264
    vt = encoder_args(EncoderChoice("h264_videotoolbox", True), out, preview=False)
    assert vt[vt.index("-b:v") + 1] == "3000k"
    for name in ("h264_videotoolbox", "h264_nvenc"):
        prev = encoder_args(EncoderChoice(name, True), out, preview=True)
        assert prev[prev.index("-b:v") + 1] == "1500k" and prev[-2:] == ["-pix_fmt", "yuv420p"]


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize("kind", ["quadrants", "grid", "silent_video", "rotated", "tone"])
def test_make_media_fixture_generates_probeable_media(make_media, ffmpeg_tools, tmp_path, kind):
    from frameflow.media.probe import probe_media
    from media_helpers import plain_run

    data = make_media(kind, seconds=1.0)
    path = tmp_path / ("m.wav" if kind == "tone" else "m.mp4")
    path.write_bytes(data)
    probe = probe_media(ffmpeg_tools.require()[1], path, plain_run)
    if kind == "tone":
        assert probe.video is None and probe.audio
        return
    assert probe.video is not None and probe.video.codec_name == "h264"
    assert (probe.display_width, probe.display_height) == (
        (240, 320) if kind == "rotated" else (320, 240)
    )
    assert bool(probe.audio) is (kind != "silent_video")
    assert make_media(kind, seconds=1.0) is data
