import os

import pytest
from frameflow.domain.enums import Platform
from frameflow.errors import ErrorCode, SourceReferenceInvalid
from frameflow.media.sources.base import SourceInput, parse_source_input, reference_from_source


def url(value):
    return parse_source_input(SourceInput(kind="url", value=value))


@pytest.mark.parametrize(
    "raw,platform,ref,pid",
    [
        (
            "https://www.bilibili.com/video/BV1GJ411x7h7?spm_id_from=333.1007&vd_source=abc#reply",
            "bilibili",
            "https://www.bilibili.com/video/BV1GJ411x7h7",
            "BV1GJ411x7h7",
        ),
        (
            "http://m.bilibili.com/video/BV1GJ411x7h7/?p=2&share_source=copy",
            "bilibili",
            "https://www.bilibili.com/video/BV1GJ411x7h7?p=2",
            "BV1GJ411x7h7_p2",
        ),
        (
            "https://www.bilibili.com/video/BV1GJ411x7h7?p=1",
            "bilibili",
            "https://www.bilibili.com/video/BV1GJ411x7h7",
            "BV1GJ411x7h7",
        ),
        (
            "https://www.bilibili.com/en/video/BV1sX14zDEBD/",
            "bilibili",
            "https://www.bilibili.com/video/BV1sX14zDEBD",
            "BV1sX14zDEBD",
        ),
        (
            "https://www.bilibili.com/video/av170001",
            "bilibili",
            "https://www.bilibili.com/video/av170001",
            "av170001",
        ),
        ("https://b23.tv/xYz123?share_medium=android", "bilibili", "https://b23.tv/xYz123", None),
        (
            "https://www.douyin.com/video/7301234567890123456?previous_page=app_code_link",
            "douyin",
            "https://www.douyin.com/video/7301234567890123456",
            "7301234567890123456",
        ),
        (
            "https://www.douyin.com/jingxuan?modal_id=7301234567890123456",
            "douyin",
            "https://www.douyin.com/video/7301234567890123456",
            "7301234567890123456",
        ),
        (
            "https://www.iesdouyin.com/share/video/7301234567890123456/?region=CN",
            "douyin",
            "https://www.douyin.com/video/7301234567890123456",
            "7301234567890123456",
        ),
        ("https://v.douyin.com/iRNBho6/", "douyin", "https://v.douyin.com/iRNBho6/", None),
        ("http://xhslink.com/o/8bcv3loYQUW", "rednote", "https://xhslink.com/o/8bcv3loYQUW", None),
        (
            (
                "https://www.rednote.com/discovery/item/695153fd00000000220088d1"
                "?xsec_token=test%2Btoken&type=video&source=webshare"
            ),
            "rednote",
            "https://www.xiaohongshu.com/explore/695153fd00000000220088d1?xsec_token=test%2Btoken",
            "695153fd00000000220088d1",
        ),
        (
            "https://www.xiaohongshu.com/explore/695153fd00000000220088d1",
            "rednote",
            "https://www.xiaohongshu.com/explore/695153fd00000000220088d1",
            "695153fd00000000220088d1",
        ),
        (
            "https://www.tiktok.com/@some.user_1/video/7301234567890123456?is_from_webapp=1&_r=1",
            "tiktok",
            "https://www.tiktok.com/@some.user_1/video/7301234567890123456",
            "7301234567890123456",
        ),
        (
            "https://m.tiktok.com/@/video/7301234567890123456",
            "tiktok",
            "https://www.tiktok.com/@_/video/7301234567890123456",
            "7301234567890123456",
        ),
        (
            "https://vt.tiktok.com/ZSabc123/",
            "tiktok",
            "https://vt.tiktok.com/ZSabc123/",
            None,
        ),
        (
            "https://www.tiktok.com/t/ZTabc123/?x=1",
            "tiktok",
            "https://www.tiktok.com/t/ZTabc123/",
            None,
        ),
        (
            "https://www.facebook.com/reel/1234567890123?mibextid=abc",
            "facebook",
            "https://www.facebook.com/reel/1234567890123",
            "1234567890123",
        ),
        (
            "https://m.facebook.com/watch/?v=1234567890123&ref=share",
            "facebook",
            "https://www.facebook.com/watch/?v=1234567890123",
            "1234567890123",
        ),
        (
            "https://www.facebook.com/some.page/videos/a-title/1234567890123/",
            "facebook",
            "https://www.facebook.com/watch/?v=1234567890123",
            "1234567890123",
        ),
        (
            "https://www.facebook.com/share/r/1AbCdEfGh/?mibextid=x",
            "facebook",
            "https://www.facebook.com/share/r/1AbCdEfGh/",
            None,
        ),
        (
            "https://fb.watch/aBcD_1234/",
            "facebook",
            "https://fb.watch/aBcD_1234/",
            None,
        ),
        (
            "https://www.youtube.com/watch?v=jNQXAC9IVRw&list=PL123&t=5s",
            "youtube",
            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "jNQXAC9IVRw",
        ),
        (
            "https://youtu.be/jNQXAC9IVRw?si=abc",
            "youtube",
            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "jNQXAC9IVRw",
        ),
        (
            "https://youtube.com/shorts/jNQXAC9IVRw",
            "youtube",
            "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            "jNQXAC9IVRw",
        ),
    ],
)
def test_urls_normalize_to_canonical_ref_and_id(raw, platform, ref, pid):
    r = url(raw)
    assert (r.platform, r.source_ref, r.platform_source_id) == (platform, ref, pid)


def test_share_text_with_chinese_prose_extracts_sanitized_url():
    dy = url(
        "7.43 复制打开抖音，看看【小明的作品】好看 https://v.douyin.com/iRNBho6/ a@B.Ys 12/31 LWz:/ "
    )
    assert (dy.platform, dy.source_ref) == ("douyin", "https://v.douyin.com/iRNBho6/")
    bb = url("【超好看的视频】 https://b23.tv/xYz123?share_medium=android&bbid=X，")
    assert (bb.platform, bb.source_ref) == ("bilibili", "https://b23.tv/xYz123")
    rn = url(
        "63 【馍馍的做法 - 小厨 | 小红书 - 你的生活兴趣社区】 😆 8bcv3loYQUW 😆 http://xhslink.com/o/8bcv3loYQUW"
    )
    assert (rn.platform, rn.source_ref) == ("rednote", "https://xhslink.com/o/8bcv3loYQUW")
    # Same canonical form every time.
    assert url("https://v.douyin.com/iRNBho6/。") == dy


@pytest.mark.parametrize(
    "raw",
    [
        "just text",
        "https://evil.com/video/BV1GJ411x7h7",
        "https://bilibili.com.evil.com/video/BV1GJ411x7h7",
        "https://xiaohongshu.com.evil.com/explore/695153fd00000000220088d1",
        "https://user:pw@www.bilibili.com/video/BV1GJ411x7h7",
        "https://www.bilibili.com:8443/video/BV1GJ411x7h7",
        "javascript:alert(1)",
        "ftp://b23.tv/x",
        "https://www.bilibili.com/read/cv123",
        "https://www.xiaohongshu.com/user/profile/abc",
        "https://tiktok.com.evil.com/@a/video/7301234567890123456",
        "https://www.tiktok.com/@some.user",
        "https://www.facebook.com/some.page",
        "https://www.facebook.com/watch/?v=../../etc",
        "https://www.youtube.com/playlist?list=PL123",
        "https://www.youtube.com/@channel",
        "https://youtu.be/short",
    ],
)
def test_rejects_unsupported_or_unsafe_urls(raw):
    with pytest.raises(SourceReferenceInvalid) as e:
        url(raw)
    assert e.value.code == ErrorCode.SOURCE_REFERENCE_INVALID
    assert "pw" not in e.value.message


def test_disabled_platform_rejected():
    with pytest.raises(SourceReferenceInvalid, match="disabled"):
        parse_source_input(
            SourceInput(kind="url", value="https://v.douyin.com/iRNBho6/"),
            disabled=frozenset({Platform.douyin}),
        )


class _Src:
    def __init__(self, platform, source_ref, platform_source_id=None):
        self.platform = platform
        self.source_ref = source_ref
        self.platform_source_id = platform_source_id


def test_local_file_reference_with_unicode_path_round_trips(tmp_path):
    f = tmp_path / "Thư mục có dấu" / "video 1.MP4"
    f.parent.mkdir()
    f.write_bytes(b"\x00" * 8)
    ref = parse_source_input(SourceInput(kind="file", value=str(f)))
    assert ref.platform == "local" and ref.source_ref.startswith("file:")
    assert ref.local_path == f.resolve()
    back = reference_from_source(_Src("local", ref.source_ref))  # type: ignore[arg-type]
    assert back.local_path == f.resolve()


@pytest.mark.parametrize("case", ["relative", "missing", "directory", "empty", "txt_extension"])
def test_local_file_reference_rejections(tmp_path, case):
    good = tmp_path / "clip.mp4"
    good.write_bytes(b"\x00" * 8)
    value = {
        "relative": "clip.mp4",
        "missing": str(tmp_path / "missing.mp4"),
        "directory": str(tmp_path),
        "empty": str(tmp_path / "empty.mp4"),
        "txt_extension": str(tmp_path / "notes.txt"),
    }[case]
    (tmp_path / "empty.mp4").write_bytes(b"")
    (tmp_path / "notes.txt").write_text("x")
    with pytest.raises(SourceReferenceInvalid):
        parse_source_input(SourceInput(kind="file", value=value))


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privileges on Windows")
def test_local_symlink_resolves_to_target(tmp_path):
    target = tmp_path / "real.mp4"
    target.write_bytes(b"\x00" * 8)
    link = tmp_path / "link.mp4"
    link.symlink_to(target)
    ref = parse_source_input(SourceInput(kind="file", value=str(link)))
    assert ref.local_path == target.resolve()


def test_reference_from_source_restores_url_platform_id():
    r = reference_from_source(
        _Src("bilibili", "https://www.bilibili.com/video/BV1GJ411x7h7", "BV1GJ411x7h7")  # type: ignore[arg-type]
    )
    assert r.platform == Platform.bilibili and r.platform_source_id == "BV1GJ411x7h7"
    assert r.local_path is None


@pytest.mark.parametrize(
    "uri,expected",
    [
        ("file:///C:/Videos/clip%2520test.mp4", r"C:\Videos\clip%20test.mp4"),
        ("file:///C:/Th%C6%B0%20m%E1%BB%A5c/a.mp4", r"C:\Thư mục\a.mp4"),
        ("file://server/share/a%20b.mp4", r"\\server\share\a b.mp4"),
    ],
)
def test_windows_file_uri_decoded_once(uri, expected):
    """Review r1: url2pathname already percent-decodes on Windows."""
    from frameflow.media.sources.local import path_from_file_uri

    assert str(path_from_file_uri(uri, windows=True)) == expected


def test_posix_file_uri_decoded_once(tmp_path):
    from frameflow.media.sources.local import path_from_file_uri

    f = tmp_path / "clip%20test.mp4"
    f.write_bytes(b"\x00" * 8)
    ref = parse_source_input(SourceInput(kind="file", value=str(f)))
    assert path_from_file_uri(ref.source_ref, windows=False) == f.resolve()


@pytest.mark.parametrize(
    "item",
    [
        SourceInput(kind="url", value="https://www.bilibili.com/video/BV1GJ411x7h7?p=²"),
        SourceInput(kind="file", value="/tmp/a\x00b.mp4"),
    ],
)
def test_odd_inputs_never_escape_the_reference_error_contract(item):
    """Review r1: parser ValueErrors stay per-input (no batch-wide 500)."""
    try:
        ref = parse_source_input(item)
    except SourceReferenceInvalid:
        return
    assert ref.platform_source_id == "BV1GJ411x7h7"  # superscript page ignored, page 1
