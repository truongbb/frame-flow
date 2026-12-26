import threading
from pathlib import Path

import pytest
from frameflow.db.repositories.artifacts import get_artifact, list_artifacts
from frameflow.db.repositories.sources import get_source_video
from frameflow.errors import ArtifactMissing
from frameflow.jobs.handlers import JobCancelled
from frameflow.media.probe import AudioStreamInfo, MediaProbe, VideoStreamInfo, probe_media
from frameflow.media.sources.proxy_job import handle_proxy, proxy_argv, proxy_required
from media_helpers import generate, moov_before_mdat, plain_run


def _probe(codec, pix, rot, dims, audio):
    w, h = (dims[1], dims[0]) if rot in (90, 270) else dims
    return MediaProbe(
        format_names=("mov",),
        duration_ms=1000,
        video=VideoStreamInfo(0, codec, pix, w, h, rot, 25.0),
        audio=(AudioStreamInfo(1, audio, 48000, 2),) if audio else (),
        subtitle_stream_count=0,
    )


@pytest.mark.parametrize(
    "codec,pix,ext,rot,dims,audio,expected",
    [
        ("h264", "yuv420p", "mp4", 0, (1920, 1080), "aac", False),
        ("h264", "yuv420p", "mp4", 0, (1920, 1080), None, False),
        ("hevc", "yuv420p", "mp4", 0, (1920, 1080), "aac", True),
        ("mpeg4", "yuv420p", "mkv", 0, (640, 480), "pcm_s16le", True),
        ("h264", "yuv420p", "mp4", 90, (1080, 1920), "aac", True),
        ("h264", "yuv444p", "mp4", 0, (1280, 720), "aac", True),
        ("h264", "yuv420p", "mp4", 0, (3840, 2160), "aac", True),
        ("h264", "yuv420p", "webm", 0, (1280, 720), "aac", True),
        ("h264", "yuv420p", "mp4", 0, (1280, 720), "opus", True),
    ],
)
def test_proxy_required_rules(codec, pix, ext, rot, dims, audio, expected):
    assert proxy_required(_probe(codec, pix, rot, dims, audio), ext) is expected


def test_proxy_is_always_created_on_windows_for_decoder_consistency(monkeypatch):
    monkeypatch.setattr("frameflow.media.sources.proxy_job.platform.system", lambda: "Windows")
    assert proxy_required(_probe("h264", "yuv420p", 0, (1280, 720), "aac"), "mp4")


def test_proxy_argv_has_faststart_scale_and_no_crop_or_speed(tmp_path):
    argv = proxy_argv(
        Path("ffmpeg"),
        tmp_path / "in.mkv",
        tmp_path / "out.mp4",
        video_stream_index=2,
        audio_stream_index=1,
    )
    assert argv[argv.index("-movflags") + 1] == "+faststart" and "-n" in argv and "-y" not in argv
    vf = argv[argv.index("-vf") + 1]
    assert "min(1280" in vf and not any(k in vf for k in ("crop", "setpts", "hflip", "atempo"))
    maps = [argv[i + 1] for i, a in enumerate(argv) if a == "-map"]
    assert maps == ["0:2", "0:1"]
    no_audio = proxy_argv(
        Path("ffmpeg"),
        tmp_path / "a",
        tmp_path / "b",
        video_stream_index=0,
        audio_stream_index=None,
    )
    assert "-c:a" not in no_audio and [
        no_audio[i + 1] for i, a in enumerate(no_audio) if a == "-map"
    ] == ["0:0"]


@pytest.mark.requires_ffmpeg
def test_proxy_job_creates_h264_faststart_proxy_with_source_duration(
    app_db,
    downloaded_source_factory,
    synthetic_media,
    job_context,
    source_services,
    proxy_job,
    project_root,
    ffmpeg_tools,
):
    src = downloaded_source_factory(synthetic_media["mpeg4_mkv"])
    ctx = job_context(proxy_job(src))
    out = handle_proxy(ctx, services=source_services)
    s = get_source_video(app_db.connection(), src.id)
    p = probe_media(ffmpeg_tools.ffprobe, project_root / s.proxy_path, run=plain_run)
    assert (
        out.state == "completed"
        and get_artifact(app_db.connection(), out.output_artifact_id).kind == "proxy"
    )
    assert s.proxy_path == f"sources/{src.id}/generations/{ctx.attempt.id}/proxy.mp4"
    assert p.video.codec_name == "h264" and p.video.pix_fmt == "yuv420p"
    assert abs(p.duration_ms - src.duration_ms) <= 100 and p.audio[0].codec_name == "aac"
    assert moov_before_mdat(project_root / s.proxy_path)


@pytest.mark.requires_ffmpeg
def test_proxy_uses_probed_video_when_first_video_is_attached_art(
    app_db,
    tmp_path,
    downloaded_source_factory,
    job_context,
    source_services,
    proxy_job,
    project_root,
    ffmpeg_tools,
    monkeypatch,
):
    """The selected absolute video index (not 0:v:0) reaches the transcode (R30).

    Stream 0 is a still cover image and stream 1 the real video. Containers disagree on
    how they label cover art, so the source probe is pinned to report stream 1 as the
    selected video, exactly as parse_ffprobe_json does for attached_pic streams.
    """
    import dataclasses

    from frameflow.media.sources import proxy_job as module

    ffmpeg = str(ffmpeg_tools.ffmpeg)
    cover = tmp_path / "cover.png"
    generate(ffmpeg, cover, "-f", "lavfi", "-i", "color=c=red:size=64x64", "-frames:v", "1")
    clip = tmp_path / "with-cover.mkv"
    generate(
        ffmpeg,
        clip,
        "-loop",
        "1",
        "-t",
        "2",
        "-i",
        str(cover),
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=25:duration=2",
        "-map",
        "0:v",
        "-map",
        "1:v",
        "-c:v:0",
        "mpeg4",
        "-c:v:1",
        "mpeg4",
        "-t",
        "2",
    )
    src = downloaded_source_factory(clip)
    real_probe = module.probe_media
    calls = {"n": 0}

    def selected_second_video(ffprobe, path, run):
        probe = real_probe(ffprobe, path, run)
        calls["n"] += 1
        if calls["n"] == 1:
            return dataclasses.replace(
                probe, video=dataclasses.replace(probe.video, index=1, width=320, height=240)
            )
        return probe

    monkeypatch.setattr(module, "probe_media", selected_second_video)
    ctx = job_context(proxy_job(src))
    out = handle_proxy(ctx, services=source_services)
    argv = next(a for a in ctx.subprocess_calls if "-movflags" in a)
    assert [argv[i + 1] for i, x in enumerate(argv) if x == "-map"] == ["0:1"]
    s = get_source_video(app_db.connection(), src.id)
    p = real_probe(ffmpeg_tools.ffprobe, project_root / s.proxy_path, run=plain_run)
    assert out.state == "completed" and (p.display_width, p.display_height) == (320, 240)


@pytest.mark.requires_ffmpeg
def test_missing_or_stale_proxy_retry_creates_new_artifact_generation(
    app_db,
    downloaded_source_factory,
    synthetic_media,
    job_context,
    source_services,
    proxy_job,
    project_root,
):
    src = downloaded_source_factory(synthetic_media["mpeg4_mkv"])
    handle_proxy(job_context(proxy_job(src)), services=source_services)
    s1 = get_source_video(app_db.connection(), src.id)
    (project_root / s1.proxy_path).unlink()
    ctx = job_context(proxy_job(s1))
    out = handle_proxy(ctx, services=source_services)
    s2 = get_source_video(app_db.connection(), src.id)
    proxies = list_artifacts(app_db.connection(), src.project_id, kind="proxy")
    assert out.state == "completed" and s2.proxy_path != s1.proxy_path
    assert {a.path for a in proxies} == {s1.proxy_path, s2.proxy_path}
    assert get_artifact(app_db.connection(), out.output_artifact_id).path == s2.proxy_path


@pytest.mark.requires_ffmpeg
def test_existing_proxy_is_reused(
    app_db, downloaded_source_factory, synthetic_media, job_context, source_services, proxy_job
):
    src = downloaded_source_factory(synthetic_media["mpeg4_mkv"])
    first = handle_proxy(job_context(proxy_job(src)), services=source_services)
    ctx = job_context(proxy_job(get_source_video(app_db.connection(), src.id)))
    second = handle_proxy(ctx, services=source_services)
    assert second.output_artifact_id == first.output_artifact_id
    assert not any("-movflags" in a for a in ctx.subprocess_calls)


@pytest.mark.requires_ffmpeg
def test_proxy_job_skips_when_source_is_playable(
    app_db, downloaded_source_factory, synthetic_media, job_context, source_services, proxy_job
):
    src = downloaded_source_factory(synthetic_media["h264_mp4"])
    out = handle_proxy(job_context(proxy_job(src)), services=source_services)
    s = get_source_video(app_db.connection(), src.id)
    assert out.state == "completed" and out.output_artifact_id is None and s.proxy_path is None


@pytest.mark.requires_ffmpeg
def test_proxy_job_cancel_kills_ffmpeg_and_registers_nothing(
    app_db,
    tmp_path,
    downloaded_source_factory,
    job_context,
    source_services,
    proxy_job,
    project_root,
    ffmpeg_tools,
):
    long = tmp_path / "long.mkv"
    generate(
        str(ffmpeg_tools.ffmpeg),
        long,
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=1280x720:rate=30:duration=30",
        "-c:v",
        "mpeg4",
        "-q:v",
        "10",
    )
    src = downloaded_source_factory(long)
    ctx = job_context(proxy_job(src))
    ctx.before_subprocess = lambda argv: (
        threading.Timer(0.3, ctx.cancel.cancel).start() if "-movflags" in argv else None
    )
    with pytest.raises(JobCancelled):
        handle_proxy(ctx, services=source_services)
    assert list_artifacts(app_db.connection(), src.project_id, kind="proxy") == []
    gen = project_root / "sources" / src.id / "generations" / ctx.attempt.id
    assert not (gen / "proxy.mp4").exists()


def test_proxy_job_without_downloaded_source_is_artifact_missing(
    make_source_video, job_context, source_services, proxy_job
):
    src = make_source_video()
    with pytest.raises(ArtifactMissing):
        handle_proxy(job_context(proxy_job(src)), services=source_services)
