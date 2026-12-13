from notices import BinaryNotice, PackageNotice, render_notices


def test_notices_include_binaries_packages_and_unknown_license():
    text = render_notices([PackageNotice("fastapi", "1.0", "MIT", ("MIT License",)), PackageNotice("mystery", "1.0", "", ())], [BinaryNotice("FFmpeg", "7.1", "GPL-3.0-or-later", "https://example/ffmpeg", "configuration: --enable-gpl"), BinaryNotice("yt-dlp", "2026", "Unlicense", "https://example/yt", "")])
    for needle in ("FFmpeg 7.1", "GPL-3.0-or-later", "configuration: --enable-gpl", "Source: https://example/ffmpeg", "yt-dlp 2026", "fastapi 1.0", "MIT License", "UNKNOWN"):
        assert needle in text


def test_notices_are_deterministic():
    a = [PackageNotice("z", "1", "MIT", ()), PackageNotice("a", "1", "MIT", ())]
    assert render_notices(a, []) == render_notices(list(reversed(a)), [])
