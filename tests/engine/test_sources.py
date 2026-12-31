import importlib.util
import subprocess
import sys
import threading

import pytest
from frameflow.db.repositories.source_credentials import get_source_credential
from frameflow.domain.enums import Platform
from frameflow.errors import ErrorCode, SourceFailureError, ToolNotInstalled
from frameflow.jobs.handlers import CancelToken, JobCancelled
from frameflow.jobs.subprocess_runner import run_cancellable_subprocess
from frameflow.media.sources.base import SourceInput, SourceMetadata, parse_source_input
from frameflow.media.sources.bilibili import BilibiliAdapter
from frameflow.media.sources.douyin import DouyinAdapter
from frameflow.media.sources.errors import classify_ytdlp_failure
from frameflow.media.sources.local import LocalFileAdapter
from frameflow.media.sources.rednote import PLUGIN_DIR, RedNoteAdapter
from frameflow.media.sources.services import adapter_for
from frameflow.media.sources.ytdlp_adapter import report_download_progress

BILI_COOKIES = ".bilibili.com\tTRUE\t/\tTRUE\t1893456000\tSESSDATA\tsess-value-abc123\n"


@pytest.mark.parametrize(
    "stderr,code",
    [
        (
            "ERROR: [Douyin] 7301234567890123456: Fresh cookies (not necessarily logged in) are needed",
            "SOURCE_AUTH_REQUIRED",
        ),
        (
            (
                "ERROR: [BiliBili] BV1xx: This video is only available for registered users. "
                "Use --cookies-from-browser or --cookies"
            ),
            "SOURCE_AUTH_REQUIRED",
        ),
        ("ERROR: [BiliBili] BV1xx: 需要登录", "SOURCE_AUTH_REQUIRED"),
        (
            "ERROR: [frameflow:rednote] 8bcv3loYQUW: AUTH_REQUIRED: source returned its login page",
            "SOURCE_AUTH_REQUIRED",
        ),
        (
            "ERROR: Unable to download JSON metadata: HTTP Error 412: Precondition Failed",
            "SOURCE_RATE_LIMITED",
        ),
        (
            "ERROR: unable to download video data: HTTP Error 429: Too Many Requests",
            "SOURCE_RATE_LIMITED",
        ),
        ("ERROR: [BiliBili] BV1xx: 啊叻？视频不见了？", "SOURCE_UNAVAILABLE"),
        ("ERROR: [Douyin] 7301234567890123456: HTTP Error 404: Not Found", "SOURCE_UNAVAILABLE"),
        (
            "ERROR: [frameflow:rednote] x: NO_VIDEO: note exposes no downloadable video streams",
            "SOURCE_UNAVAILABLE",
        ),
        (
            (
                "ERROR: Unable to download webpage: <urlopen error [Errno 8] nodename nor servname "
                "provided, or not known>"
            ),
            "SOURCE_NETWORK_ERROR",
        ),
        (
            (
                "ERROR: [frameflow:rednote] x: Unable to download webpage: <urlopen error "
                "[Errno 61] Connection refused>"
            ),
            "SOURCE_NETWORK_ERROR",
        ),
        (
            "ERROR: [Douyin] 7301234567890123456: Unable to extract render data",
            "SOURCE_EXTRACTOR_FAILED",
        ),
        ("Traceback (most recent call last): KeyError: 'aweme_detail'", "SOURCE_EXTRACTOR_FAILED"),
        ("ERROR: Unsupported URL: https://xhslink.com/o/x", "SOURCE_EXTRACTOR_FAILED"),
    ],
)
def test_classify_ytdlp_failures(stderr, code):
    assert classify_ytdlp_failure(stderr, had_cookies=False).code == code


def test_fresh_cookies_message_is_auth_required_with_update_suggestion():
    f = classify_ytdlp_failure(
        "ERROR: [Douyin] x: Fresh cookies (not necessarily logged in) are needed", had_cookies=True
    )
    assert f.code == "SOURCE_AUTH_REQUIRED" and "update yt-dlp" in f.suggestion


def test_classification_detail_strips_signed_query_strings():
    f = classify_ytdlp_failure(
        "ERROR: unable to download https://cdn.example/v.mp4?sign=abc&expires=1 HTTP Error 404",
        had_cookies=False,
    )
    assert "sign=abc" not in f.detail and "https://cdn.example/v.mp4" in f.detail


def test_media_403_is_access_denied_with_actionable_copy_not_extractor_failure():
    failure = classify_ytdlp_failure(
        "ERROR: unable to download video data: HTTP Error 403: Forbidden", had_cookies=False
    )
    assert failure.code == ErrorCode.SOURCE_AUTH_REQUIRED
    assert "denied access" in failure.message
    assert "cookies" in failure.suggestion and "Settings" in failure.suggestion


def _ref(value):
    return parse_source_input(SourceInput(kind="url", value=value))


def _ctx(job_context, make_job, platform="bilibili"):
    return job_context(make_job(kind="download", state="queued"))


def _bili(services):
    return BilibiliAdapter(
        tool=services.tool, credentials=services.credentials, ffmpeg=services.ffmpeg
    )


def test_download_reports_transfer_bytes_speed_and_eta_before_completion(
    fake_ytdlp, source_services, job_context, make_job, tmp_path
):
    ref = _ref("https://www.bilibili.com/video/BV1GJ411x7h7")
    media = tmp_path / "transfer.mp4"
    media.write_bytes(b"test video")
    fake_ytdlp.scenario(
        ref.source_ref,
        media=str(media),
        progress=[
            {
                "downloaded_bytes": 1048576,
                "total_bytes": 4194304,
                "speed": 524288,
                "eta": 6,
            }
        ],
    )
    ctx = _ctx(job_context, make_job)
    _bili(source_services).download(ref, ctx, ctx.work_dir / "download")
    assert any(
        "1.0 MiB / 4.0 MiB" in message and "512.0 KiB/s" in message and "6s remaining" in message
        for _, message in ctx.progress_calls
    )


@pytest.mark.parametrize(
    "line",
    [
        "ordinary stdout",
        "frameflow-progress:not-json",
        "frameflow-progress:[]",
        'frameflow-progress:{"downloaded_bytes": true, "total_bytes": "bad"}',
    ],
)
def test_invalid_progress_does_not_crash_or_expose_untrusted_fields(job_context, make_job, line):
    ctx = _ctx(job_context, make_job)
    report_download_progress(ctx, line)
    assert all(
        0 <= fraction <= 1 and "bad" not in message for fraction, message in ctx.progress_calls
    )


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_subprocess_reports_live_lines_on_calling_thread_before_child_exits(tmp_path, stream):
    sentinel = tmp_path / "continue"
    owner = threading.get_ident()
    seen = []
    script = (
        "import pathlib,sys,time\n"
        f"sentinel=pathlib.Path({str(sentinel)!r})\n"
        f"print('transfer-live',file=sys.{stream},flush=True)\n"
        "deadline=time.monotonic()+2\n"
        "while not sentinel.exists() and time.monotonic()<deadline: time.sleep(.01)\n"
        "sys.exit(0 if sentinel.exists() else 9)\n"
    )

    def on_line(line):
        seen.append((threading.get_ident(), line))
        sentinel.touch()

    result = run_cancellable_subprocess(
        [sys.executable, "-c", script],
        cancel=CancelToken(),
        timeout_s=3,
        on_output_line=on_line,
    )
    assert result.returncode == 0
    assert seen == [(owner, "transfer-live")]


def test_subprocess_ignores_oversized_callback_line_but_keeps_following_progress():
    seen = []
    result = run_cancellable_subprocess(
        [sys.executable, "-c", "import sys;sys.stderr.write('x'*200000+'\\nprogress-ok\\n')"],
        cancel=CancelToken(),
        timeout_s=3,
        on_output_line=seen.append,
    )
    assert result.returncode == 0 and seen == ["progress-ok"]
    assert len(result.stderr) == 200013


def test_rednote_download_prefers_published_stream_with_original_fallback(
    fake_ytdlp, source_services, job_context, make_job, tmp_path
):
    ref = _ref("https://xhslink.com/o/8bcv3loYQUW")
    media = tmp_path / "published.mp4"
    media.write_bytes(b"published video")
    fake_ytdlp.scenario(ref.source_ref, media=str(media))
    adapter = adapter_for(Platform.rednote, source_services)
    ctx = _ctx(job_context, make_job)
    adapter.download(ref, ctx, ctx.work_dir / "download")
    argv = fake_ytdlp.calls()[-1]["argv"]
    assert argv[argv.index("-f") + 1] == "b[format_id!=direct]/b"


def test_ytdlp_inspect_argv_has_double_dash_and_per_call_cookie_file(
    fake_ytdlp, source_services, job_context, make_job, app_data_dir
):
    ref = _ref("https://www.bilibili.com/video/BV1GJ411x7h7")
    source_services.credentials.import_cookies(Platform.bilibili, BILI_COOKIES.encode())
    fake_ytdlp.scenario(
        ref.source_ref, info={"id": "BV1GJ411x7h7", "title": "标题", "duration": 12.5}
    )
    meta = _bili(source_services).inspect(ref, _ctx(job_context, make_job))
    call = fake_ytdlp.calls()[-1]
    assert call["argv"][-2:] == ["--", ref.source_ref] and call["cookie_file_existed"]
    assert "--ignore-config" in call["argv"] and "--no-plugin-dirs" in call["argv"]
    assert meta == SourceMetadata("bilibili", "BV1GJ411x7h7", "标题", 12500)
    assert list((app_data_dir / "tmp" / "credentials").iterdir()) == []
    cred = get_source_credential(source_services.credentials.db.connection(), Platform.bilibili)
    assert cred.status == "working"


def test_ytdlp_inspect_without_credential_has_no_cookie_args(
    fake_ytdlp, source_services, job_context, make_job
):
    ref = _ref("https://v.douyin.com/iRNBho6/")
    fake_ytdlp.scenario(ref.source_ref, info={"id": "7301234567890123456", "duration": 3})
    adapter = DouyinAdapter(
        tool=source_services.tool,
        credentials=source_services.credentials,
        ffmpeg=source_services.ffmpeg,
    )
    meta = adapter.inspect(ref, _ctx(job_context, make_job))
    assert "--cookies" not in fake_ytdlp.calls()[-1]["argv"]
    assert meta.platform_source_id == "7301234567890123456" and meta.title is None


def test_rednote_adapter_selects_only_the_plugin_extractor(
    fake_ytdlp, source_services, job_context, make_job
):
    ref = _ref("http://xhslink.com/o/8bcv3loYQUW")
    fake_ytdlp.scenario(
        ref.source_ref, info={"id": "695153fd00000000220088d1", "duration": 308.709}
    )
    adapter = adapter_for(Platform.rednote, source_services)
    assert isinstance(adapter, RedNoteAdapter)
    meta = adapter.inspect(ref, _ctx(job_context, make_job))
    argv = fake_ytdlp.calls()[-1]["argv"]
    i = argv.index("--plugin-dirs")
    assert argv[i - 1] == "--no-plugin-dirs" and argv[i + 1] == str(PLUGIN_DIR)
    assert argv[argv.index("--use-extractors") + 1] == "frameflow:rednote"
    assert meta.platform_source_id == "695153fd00000000220088d1" and meta.duration_ms == 308709


@pytest.mark.parametrize(
    "link,platform",
    [
        ("https://www.tiktok.com/@a/video/7301234567890123456", Platform.tiktok),
        ("https://www.facebook.com/reel/1234567890123", Platform.facebook),
        ("https://youtu.be/jNQXAC9IVRw", Platform.youtube),
    ],
)
def test_new_platforms_download_at_most_full_hd_in_a_format_the_app_plays(
    fake_ytdlp, source_services, job_context, make_job, link, platform
):
    ref = _ref(link)
    fake_ytdlp.scenario(ref.source_ref, info={"id": ref.platform_source_id, "duration": 9})
    adapter = adapter_for(platform, source_services)
    assert adapter.inspect(ref, _ctx(job_context, make_job)).platform == platform
    argv = fake_ytdlp.calls()[-1]["argv"]
    assert argv[argv.index("-S") + 1] == "res:1080,vcodec:h264,acodec:aac"
    assert "--no-plugin-dirs" in argv and argv[-2:] == ["--", ref.source_ref]


@pytest.mark.parametrize("info", [{"is_live": True}, {"live_status": "is_upcoming"}])
def test_live_stream_is_refused_before_an_endless_download(
    fake_ytdlp, source_services, job_context, make_job, info
):
    ref = _ref("https://youtu.be/jNQXAC9IVRw")
    fake_ytdlp.scenario(ref.source_ref, info={"id": "jNQXAC9IVRw", **info})
    with pytest.raises(SourceFailureError) as e:
        adapter_for(Platform.youtube, source_services).inspect(ref, _ctx(job_context, make_job))
    assert e.value.code == ErrorCode.SOURCE_UNAVAILABLE


@pytest.mark.parametrize(
    "info", [{"_type": "playlist", "id": "x", "entries": []}, {"title": "no id"}, "not json"]
)
def test_ytdlp_inspect_playlist_or_missing_id_is_extractor_failed(
    fake_ytdlp, source_services, job_context, make_job, info
):
    ref = _ref("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(ref.source_ref, info=info)
    with pytest.raises(SourceFailureError) as e:
        _bili(source_services).inspect(ref, _ctx(job_context, make_job))
    assert e.value.code == ErrorCode.SOURCE_EXTRACTOR_FAILED


def test_ytdlp_without_active_install_is_tool_not_installed(
    app_db, source_services, job_context, make_job
):
    app_db.connection().execute("UPDATE tool_installs SET is_active=0")
    with pytest.raises(ToolNotInstalled):
        _bili(source_services).inspect(
            _ref("https://www.bilibili.com/video/BV1GJ411x7h7"), _ctx(job_context, make_job)
        )


@pytest.mark.requires_ffmpeg
def test_ytdlp_download_returns_hashed_file_inside_dest(
    fake_ytdlp, source_services, job_context, make_job, synthetic_media
):
    from frameflow.domain.hashing import sha256_file

    ref = _ref("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(ref.source_ref, media=str(synthetic_media["h264_mp4"]))
    ctx = _ctx(job_context, make_job)
    dl = _bili(source_services).download(ref, ctx, ctx.work_dir / "download")
    assert dl.path == (ctx.work_dir / "download" / "original.mp4").resolve() and dl.ext == "mp4"
    assert dl.sha256 == sha256_file(synthetic_media["h264_mp4"])
    argv = fake_ytdlp.calls()[-1]["argv"]
    assert argv[argv.index("--ffmpeg-location") + 1] == str(source_services.ffmpeg.ffmpeg)


@pytest.mark.requires_ffmpeg
def test_ytdlp_download_rejects_output_path_outside_dest(
    fake_ytdlp, source_services, job_context, make_job, synthetic_media, tmp_path
):
    outside = tmp_path / "elsewhere.mp4"
    outside.write_bytes(b"x")
    ref = _ref("https://www.bilibili.com/video/BV1GJ411x7h7")
    fake_ytdlp.scenario(
        ref.source_ref, media=str(synthetic_media["h264_mp4"]), print_path=str(outside)
    )
    ctx = _ctx(job_context, make_job)
    with pytest.raises(SourceFailureError) as e:
        _bili(source_services).download(ref, ctx, ctx.work_dir / "download")
    assert e.value.code == ErrorCode.SOURCE_EXTRACTOR_FAILED


def test_auth_failure_with_cookies_marks_credential_failing_and_success_marks_working(
    fake_ytdlp, source_services, job_context, make_job
):
    conn = source_services.credentials.db.connection()
    ref = _ref("https://www.bilibili.com/video/BV1GJ411x7h7")
    source_services.credentials.import_cookies(Platform.bilibili, BILI_COOKIES.encode())
    fake_ytdlp.scenario(ref.source_ref, exit_code=1, stderr="ERROR: [BiliBili] BV1: login required")
    with pytest.raises(SourceFailureError) as e:
        _bili(source_services).inspect(ref, _ctx(job_context, make_job))
    assert e.value.code == ErrorCode.SOURCE_AUTH_REQUIRED and e.value.retryable is False
    c = get_source_credential(conn, Platform.bilibili)
    assert c.status == "failing" and c.last_failure_code == "SOURCE_AUTH_REQUIRED"
    fake_ytdlp.scenario(ref.source_ref, exit_code=1, stderr="ERROR: HTTP Error 429")
    with pytest.raises(SourceFailureError):
        _bili(source_services).inspect(ref, _ctx(job_context, make_job))
    assert get_source_credential(conn, Platform.bilibili).status == "failing"  # unchanged
    fake_ytdlp.scenario(ref.source_ref, info={"id": "BV1GJ411x7h7"})
    _bili(source_services).inspect(ref, _ctx(job_context, make_job))
    assert get_source_credential(conn, Platform.bilibili).status == "working"


def test_cookie_values_never_reach_error_message(
    fake_ytdlp, source_services, job_context, make_job
):
    ref = _ref("https://v.douyin.com/iRNBho6/")
    source_services.credentials.import_cookies(
        Platform.douyin,
        b".douyin.com\tTRUE\t/\tTRUE\t1893456000\tsessionid\tdy-secret-123456\n"
        b".douyin.com\tTRUE\t/\tTRUE\t1893456000\tflag\tq7\n",
    )
    fake_ytdlp.scenario(
        ref.source_ref,
        exit_code=1,
        echo_cookies_to_stderr=True,
        stderr="ERROR: [Douyin] x: q7 dy-secret-123456 Fresh cookies are needed",
    )
    adapter = adapter_for(Platform.douyin, source_services)
    with pytest.raises(SourceFailureError) as e:
        adapter.inspect(ref, _ctx(job_context, make_job))
    assert "dy-secret-123456" not in e.value.message and " q7 " not in e.value.message
    assert e.value.code == ErrorCode.SOURCE_AUTH_REQUIRED


def test_local_adapter_copies_with_hash_and_honours_cancel(tmp_path, job_context, make_job):
    import hashlib

    src = tmp_path / "clip.mp4"
    src.write_bytes(b"abcdefghijkl")
    ref = parse_source_input(SourceInput(kind="file", value=str(src)))
    ctx = _ctx(job_context, make_job)
    dl = LocalFileAdapter(chunk_size=4).download(ref, ctx, ctx.work_dir / "a")
    assert dl.sha256 == hashlib.sha256(b"abcdefghijkl").hexdigest() and dl.size_bytes == 12
    assert dl.path.name == "original.mp4" and dl.path.read_bytes() == b"abcdefghijkl"

    class CancelAfterFirst(LocalFileAdapter):
        pass

    ctx2 = _ctx(job_context, make_job)
    calls = {"n": 0}
    real = ctx2.cancel.raise_if_cancelled

    def counting():
        calls["n"] += 1
        if calls["n"] == 1:
            ctx2.cancel.cancel()
        real()

    ctx2.cancel.raise_if_cancelled = counting  # type: ignore[method-assign]
    with pytest.raises(JobCancelled):
        CancelAfterFirst(chunk_size=4).download(ref, ctx2, ctx2.work_dir / "b")
    assert not (ctx2.work_dir / "b" / "original.mp4").exists()


def test_local_adapter_missing_file_is_source_unavailable(tmp_path, job_context, make_job):
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"x")
    ref = parse_source_input(SourceInput(kind="file", value=str(src)))
    src.unlink()
    with pytest.raises(SourceFailureError) as e:
        LocalFileAdapter().inspect(ref, _ctx(job_context, make_job))
    assert e.value.code == ErrorCode.SOURCE_UNAVAILABLE


def test_local_adapter_inspect_title_is_stem(tmp_path, job_context, make_job):
    src = tmp_path / "Món ngon.MOV"
    src.write_bytes(b"x")
    ref = parse_source_input(SourceInput(kind="file", value=str(src)))
    meta = LocalFileAdapter().inspect(ref, _ctx(job_context, make_job))
    assert meta.title == "Món ngon" and meta.platform_source_id is None


# --- RedNote extractor plugin (runs inside the pinned yt-dlp; offline) ---

yt_dlp = pytest.importorskip("yt_dlp")
PLUGIN_FILE = (
    PLUGIN_DIR / "frameflow_rednote" / "yt_dlp_plugins" / "extractor" / "frameflow_rednote.py"
)


def _plugin():
    spec = importlib.util.spec_from_file_location("frameflow_rednote_plugin", PLUGIN_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rednote_plugin_url_rules_and_note_parsing():
    from yt_dlp.utils import ExtractorError

    plugin = _plugin()
    ie = plugin.FrameFlowRedNoteIE
    u = "https://www.rednote.com/discovery/item/695153fd00000000220088d1?xsec_token=t&type=video"
    assert ie.suitable(u) and ie.suitable("https://xhslink.com/o/8bcv3loYQUW")
    assert not ie.suitable("https://www.bilibili.com/video/BV1GJ411x7h7")
    assert plugin.classify_url(u) == ("695153fd00000000220088d1", False)
    assert plugin.classify_url("https://www.rednote.com/login")[1]
    with pytest.raises(ExtractorError, match="UNEXPECTED_REDIRECT"):
        plugin.classify_url("https://evil.example/explore/695153fd00000000220088d1")
    note = {"note": {"noteDetailMap": {"id": {"note": {"video": {"media": {}}}}}}}
    assert plugin.parse_note(note, "id")["video"] == {"media": {}}
    with pytest.raises(ExtractorError, match="NOTE_UNAVAILABLE"):
        plugin.parse_note({"login": {}}, "id")


def test_rednote_plugin_prefers_full_cover_over_blocky_preview():
    from yt_dlp import YoutubeDL

    plugin = _plugin()
    # The preview URL sorts after the full one: yt-dlp's URL tie-break used to pick it.
    note = {"imageList": [{
        "width": 1080, "height": 1440,
        "urlDefault": "//sns-webpic-qc.xhscdn.com/1/a/x!nd_dft_wlteh_webp_3",
        "urlPre": "http://sns-webpic-qc.xhscdn.com/1/a/x!nd_prv_wlteh_webp_3",
    }, "junk", {"urlDefault": "javascript:alert(1)"}]}
    thumbs = plugin.cover_thumbnails(note)
    assert [t["preference"] for t in thumbs] == [1, -10]
    assert thumbs[0]["url"].startswith("https://sns-webpic-qc") and thumbs[0]["width"] == 1080
    with YoutubeDL({"quiet": True}) as ydl:
        ydl._sort_thumbnails(thumbs)
    assert "_dft_" in thumbs[-1]["url"]  # yt-dlp writes the last (best) one
    assert plugin.cover_thumbnails({}) == [] and plugin.cover_thumbnails({"imageList": None}) == []


def test_rednote_plugin_uses_site_root_referer_and_reports_login():
    from unittest.mock import patch

    from yt_dlp.extractor.xiaohongshu import XiaoHongShuIE
    from yt_dlp.utils import ExtractorError

    plugin = _plugin()
    note_url = "https://www.rednote.com/discovery/item/695153fd00000000220088d1?xsec_token=t"

    class Response:
        def __init__(self, url):
            self.url = url

        def read(self):
            return b"public page fixture"

        def close(self):
            pass

    class Downloader:
        def __init__(self, final):
            self.final = final
            self.params = {}

        def urlopen(self, request):
            return Response(self.final)

    ie = plugin.FrameFlowRedNoteIE(Downloader(note_url))
    ie._search_json = lambda *a, **k: {
        "note": {"noteDetailMap": {"695153fd00000000220088d1": {"note": {"video": {"media": {}}}}}}
    }
    with patch.object(
        XiaoHongShuIE, "_real_extract", return_value={"formats": [{"url": "https://x.invalid/v"}]}
    ):
        result = ie._real_extract("https://xhslink.com/o/8bcv3loYQUW")
    assert result["http_headers"]["Referer"] == "https://www.xiaohongshu.com/"
    assert result["id"] == "695153fd00000000220088d1"
    login = plugin.FrameFlowRedNoteIE(Downloader("https://www.rednote.com/login?redirect=x"))
    with pytest.raises(ExtractorError, match="AUTH_REQUIRED"):
        login._real_extract("https://xhslink.com/o/8bcv3loYQUW")


def test_rednote_plugin_loads_in_pinned_ytdlp_and_reports_network_failure_offline():
    """yt-dlp loads the plugin from PLUGIN_DIR and routes share links to it (no egress)."""
    cp = subprocess.run(
        [
            sys.executable,
            "-m",
            "yt_dlp",
            "--ignore-config",
            "--no-plugin-dirs",
            "--plugin-dirs",
            str(PLUGIN_DIR),
            "--use-extractors",
            "frameflow:rednote",
            "--proxy",
            "http://127.0.0.1:9",
            "--socket-timeout",
            "3",
            "--retries",
            "0",
            "--dump-single-json",
            "--skip-download",
            "--",
            "https://xhslink.com/o/8bcv3loYQUW",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert cp.returncode != 0 and "[frameflow:rednote]" in cp.stderr
    assert classify_ytdlp_failure(cp.stderr, had_cookies=False).code == "SOURCE_NETWORK_ERROR"


def test_threads_do_not_share_cookie_temp_files(fake_ytdlp, source_services, job_context, make_job):
    ref = _ref("https://www.bilibili.com/video/BV1GJ411x7h7")
    source_services.credentials.import_cookies(Platform.bilibili, BILI_COOKIES.encode())
    fake_ytdlp.scenario(ref.source_ref, info={"id": "BV1GJ411x7h7"})
    ctxs = [_ctx(job_context, make_job) for _ in range(3)]
    errors = []

    def run(ctx):
        try:
            _bili(source_services).inspect(ref, ctx)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(c,)) for c in ctxs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    paths = {c["argv"][c["argv"].index("--cookies") + 1] for c in fake_ytdlp.calls()}
    assert errors == [] and len(paths) == 3
