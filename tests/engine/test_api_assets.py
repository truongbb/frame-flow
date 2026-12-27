import os

import pytest
from conftest import png_bytes
from frameflow.domain.hashing import sha256_bytes

PNG = png_bytes()


def test_import_project_asset_png_returns_immutable_artifact(
    api_client, project, project_root, project_headers
):
    r = api_client.post(
        f"/projects/{project.id}/assets",
        headers=project_headers,
        data={"kind": "watermark"},
        files={"file": ("w.png", PNG, "image/png")},
    )
    a = r.json()
    assert r.status_code == 201, r.text
    assert a["path"] == f"assets/{a['id']}.png" and a["source_video_id"] is None
    assert (project_root / a["path"]).read_bytes() == PNG and a["sha256"] == sha256_bytes(PNG)
    assert a["kind"] == "watermark" and a["producer_step"] == "asset_import"


@pytest.mark.parametrize(
    "content", [b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"\0" * (20 * 1024 * 1024 + 1)]
)
def test_import_project_asset_rejects_svg_and_oversized(
    api_client, project, project_root, project_headers, content
):
    r = api_client.post(
        f"/projects/{project.id}/assets",
        headers=project_headers,
        data={"kind": "watermark"},
        files={"file": ("w.png", content, "image/png")},
    )
    assert r.status_code == 422 and r.json()["code"] == "ASSET_INVALID"
    assets = project_root / "assets"
    assert not assets.exists() or list(assets.iterdir()) == []


def test_import_font_asset(api_client, project, project_headers):
    r = api_client.post(
        f"/projects/{project.id}/assets",
        headers=project_headers,
        data={"kind": "font"},
        files={"file": ("f.ttf", b"\x00\x01\x00\x00" + b"\0" * 64, "font/ttf")},
    )
    assert r.status_code == 201 and r.json()["kind"] == "font" and r.json()["path"].endswith(".ttf")


def test_import_asset_path_project_must_match_header(api_client, make_project, project_headers):
    other = make_project()
    r = api_client.post(
        f"/projects/{other.id}/assets",
        headers=project_headers,
        data={"kind": "watermark"},
        files={"file": ("w.png", PNG, "image/png")},
    )
    assert r.status_code == 404


def test_download_artifact_streams_file_after_ownership_check(
    api_client, project_headers, make_artifact
):
    art = make_artifact(kind="render", rel_path="outputs/s/x/video.mp4", content=b"\x00\x01video")
    r = api_client.get(f"/artifacts/{art.id}/download", headers=project_headers)
    assert r.status_code == 200 and r.content == b"\x00\x01video"
    assert r.headers["content-disposition"].startswith("attachment;")
    assert r.headers["etag"] == f'"{art.sha256}"' and r.headers["content-type"] == "video/mp4"


def test_download_cross_project_404(api_client, make_project, make_artifact, project_headers):
    other = make_project()
    art = make_artifact(
        kind="render", rel_path="outputs/x.mp4", content=b"v", project_override=other
    )
    r = api_client.get(f"/artifacts/{art.id}/download", headers=project_headers)
    assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"


def test_download_missing_or_stale_file_is_artifact_missing(
    api_client, app_db, project_root, project_headers, make_artifact
):
    gone = make_artifact(kind="render", rel_path="outputs/gone.mp4", content=b"v")
    (project_root / gone.path).unlink()
    r = api_client.get(f"/artifacts/{gone.id}/download", headers=project_headers)
    assert r.status_code == 404 and r.json()["code"] == "ARTIFACT_MISSING"
    stale = make_artifact(kind="render", rel_path="outputs/stale.mp4", content=b"v")
    app_db.connection().execute("UPDATE artifacts SET status='stale' WHERE id=?", (stale.id,))
    r = api_client.get(f"/artifacts/{stale.id}/download", headers=project_headers)
    assert r.status_code == 404 and r.json()["code"] == "ARTIFACT_MISSING"
    resized = make_artifact(kind="render", rel_path="outputs/resized.mp4", content=b"v")
    (project_root / resized.path).write_bytes(b"longer")
    assert (
        api_client.get(f"/artifacts/{resized.id}/download", headers=project_headers).status_code
        == 404
    )


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_download_symlink_escape_403(
    api_client, project_root, tmp_path, project_headers, make_artifact
):
    secret = tmp_path / "outside.txt"
    secret.write_text("secret")
    art = make_artifact(kind="manifest", rel_path="outputs/link.json", content=b"x")
    (project_root / art.path).unlink()
    (project_root / art.path).symlink_to(secret)
    r = api_client.get(f"/artifacts/{art.id}/download", headers=project_headers)
    assert r.status_code == 403 and r.json()["code"] == "PATH_OUTSIDE_PROJECT"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_import_asset_refuses_assets_symlink_leaving_project(
    api_client, project, project_root, project_headers, tmp_path
):
    """Review r1: the upload must not follow an assets symlink outside the project."""
    outside = tmp_path / "outside-assets"
    outside.mkdir()
    assets = project_root / "assets"
    if assets.exists():
        assets.rmdir()
    assets.symlink_to(outside)
    r = api_client.post(
        f"/projects/{project.id}/assets",
        headers=project_headers,
        data={"kind": "watermark"},
        files={"file": ("w.png", PNG, "image/png")},
    )
    assert r.status_code == 403 and r.json()["code"] == "PATH_OUTSIDE_PROJECT"
    assert list(outside.iterdir()) == []


@pytest.mark.requires_ffmpeg
def test_import_music_keeps_only_its_sound(
    api_client, project, project_root, project_headers, make_media, ffmpeg_tools, tmp_path
):
    from frameflow.media.probe import probe_media
    from media_helpers import generate, plain_run

    ffmpeg, ffprobe = ffmpeg_tools.require()
    # An MP3 with cover art, as music files usually are.
    cover = tmp_path / "cover.png"
    cover.write_bytes(png_bytes((64, 64)))
    generate(
        *(str(ffmpeg), tmp_path / "song.mp3", "-f", "lavfi", "-i", "sine=duration=2"),
        *("-i", str(cover), "-map", "0", "-map", "1", "-c:v", "png"),
        *("-disposition:v", "attached_pic", "-metadata", "title=Secret"),
    )
    r = api_client.post(
        f"/projects/{project.id}/assets",
        headers=project_headers,
        data={"kind": "music"},
        files={"file": ("bài hát.mp3", (tmp_path / "song.mp3").read_bytes(), "audio/mpeg")},
    )
    assert r.status_code == 201, r.text
    a = r.json()
    stored = project_root / a["path"]
    assert a["kind"] == "music" and a["path"] == f"assets/{a['id']}.m4a"
    assert a["sha256"] == sha256_bytes(stored.read_bytes())
    probe = probe_media(ffprobe, stored, plain_run)
    assert probe.video is None and probe.audio[0].codec_name == "aac"
    assert abs(probe.duration_ms - 2_000) < 100 and b"Secret" not in stored.read_bytes()
    assert [p.name for p in stored.parent.iterdir()] == [stored.name]


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize("case", ["not_audio", "silent_video", "too_short"])
def test_import_music_refuses_a_file_without_usable_sound(
    api_client, project, project_root, project_headers, make_media, ffmpeg_tools, case
):
    content = {
        "not_audio": lambda: b"this is text" * 100,
        "silent_video": lambda: make_media("silent_video", seconds=2.0),
        "too_short": lambda: make_media("tone", seconds=0.4),
    }[case]()
    r = api_client.post(
        f"/projects/{project.id}/assets",
        headers=project_headers,
        data={"kind": "music"},
        files={"file": ("m.mp3", content, "audio/mpeg")},
    )
    assert r.status_code == 422 and r.json()["code"] == "ASSET_INVALID", r.text
    assert not (project_root / "assets").exists() or not list((project_root / "assets").iterdir())


@pytest.mark.requires_ffmpeg
def test_import_music_that_never_finishes_reading_is_refused_and_cleaned_up(
    api_client, project, project_root, project_headers, ffmpeg_tools, monkeypatch
):
    import subprocess

    from frameflow.media import music

    def stuck(argv, *, timeout_s=None):
        raise subprocess.TimeoutExpired(argv, 60)

    monkeypatch.setattr(music, "_run", stuck)
    r = api_client.post(
        f"/projects/{project.id}/assets",
        headers=project_headers,
        data={"kind": "music"},
        files={"file": ("m.mp3", b"x" * 100, "audio/mpeg")},
    )
    assert r.status_code == 422 and r.json()["code"] == "ASSET_INVALID", r.text
    assert not list((project_root / "assets").iterdir())
