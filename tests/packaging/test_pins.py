"""Pinned-input mechanism, exercised only with local synthetic bytes (no network)."""

import hashlib
import io
import json
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from fetch_pinned import CrossTargetRefused, fetch
from pins import (
    HashMismatch,
    PinnedArtifact,
    PinnedFile,
    PinsInvalid,
    UnsafeArchiveMember,
    download_verified,
    extract_all,
    extract_members,
    load_pins,
    stage_artifact,
)

REPO = Path(__file__).resolve().parents[2]
MAC = "aarch64-apple-darwin"
WIN = "x86_64-pc-windows-msvc"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def write_pins(directory: Path, name: str, *, sha256: str, **target_overrides: object) -> Path:
    entry: dict[str, object] = {
        "url": "https://example.invalid/ffmpeg.zip",
        "sha256": sha256,
        "kind": "archive",
        "files": [{"dest": "ffmpeg/ffmpeg", "archive_member": "bin/ffmpeg", "sha256": "b" * 64}],
        "notice_members": [],
    }
    entry.update(target_overrides)
    data = {
        "name": name,
        "version": "7.1",
        "license": "GPL-3.0-or-later",
        "source_url": "https://example.invalid/ffmpeg-7.1.tar.xz",
        "targets": {MAC: entry},
    }
    path = directory / f"{name}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def make_tar(directory: Path, files: dict[str, bytes], name: str = "a.tar.gz") -> Path:
    path = directory / name
    with tarfile.open(path, "w:gz") as tar:
        for member, data in files.items():
            info = tarfile.TarInfo(member)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))
    return path


def make_tar_with_symlink(directory: Path, member: str, *, target: str) -> Path:
    path = directory / "link.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.type = tarfile.SYMTYPE
        info.linkname = target
        tar.addfile(info)
    return path


def make_zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for member, data in files.items():
            zf.writestr(member, data)
    return buf.getvalue()


class CountingOpener:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.calls = 0

    def __call__(self, url: str) -> io.BytesIO:
        self.calls += 1
        return io.BytesIO(self.data)


def ffmpeg_artifact(arc_bytes: bytes, files: dict[str, bytes]) -> PinnedArtifact:
    return PinnedArtifact(
        name="ffmpeg",
        version="1",
        url="https://example.invalid/f.zip",
        sha256=sha(arc_bytes),
        kind="archive",
        files=tuple(
            PinnedFile(dest=f"ffmpeg/{n.rsplit('/', 1)[-1]}", archive_member=n, sha256=sha(b))
            for n, b in files.items()
        ),
        license="GPL-3.0-or-later",
        notice_members=(),
        source_url="https://example.invalid/src",
    )


# ------------------------------------------------------------------------------ load_pins


@pytest.mark.parametrize("bad", ["TBD", "", "abc", "G" * 64, "A" * 64, "UNVERIFIED"])
def test_load_pins_rejects_placeholder_sha(tmp_path, bad):
    write_pins(tmp_path, "ffmpeg", sha256=bad)
    with pytest.raises(PinsInvalid, match="ffmpeg"):
        load_pins(tmp_path, MAC, names=["ffmpeg"])


def test_load_pins_rejects_unknown_target(tmp_path):
    write_pins(tmp_path, "ffmpeg", sha256="a" * 64)
    with pytest.raises(PinsInvalid, match="x86_64-unknown-linux-gnu"):
        load_pins(tmp_path, "x86_64-unknown-linux-gnu", names=["ffmpeg"])


def test_load_pins_rejects_missing_target_entry(tmp_path):
    write_pins(tmp_path, "ffmpeg", sha256="a" * 64)
    with pytest.raises(PinsInvalid, match=WIN):
        load_pins(tmp_path, WIN, names=["ffmpeg"])


@pytest.mark.parametrize(
    "override",
    [
        {"url": "http://example.invalid/plain"},
        {"url": "UNVERIFIED"},
        {"kind": "folder"},
        {"files": []},
        {"files": [{"dest": "../escape", "archive_member": "bin/ffmpeg", "sha256": "b" * 64}]},
        {"files": [{"dest": "ffmpeg/ffmpeg", "archive_member": "/abs", "sha256": "b" * 64}]},
        {"files": [{"dest": "ffmpeg/ffmpeg", "archive_member": "UNVERIFIED", "sha256": "b" * 64}]},
        {"files": [{"dest": "ffmpeg/ffmpeg", "archive_member": "bin/ffmpeg", "sha256": "TBD"}]},
    ],
)
def test_load_pins_rejects_malformed_target_fields(tmp_path, override):
    write_pins(tmp_path, "ffmpeg", sha256="a" * 64, **override)
    with pytest.raises(PinsInvalid, match="ffmpeg"):
        load_pins(tmp_path, MAC, names=["ffmpeg"])


def test_load_pins_rejects_placeholder_version(tmp_path):
    path = write_pins(tmp_path, "ffmpeg", sha256="a" * 64)
    data = json.loads(path.read_text())
    data["version"] = "UNVERIFIED"
    path.write_text(json.dumps(data))
    with pytest.raises(PinsInvalid, match="version"):
        load_pins(tmp_path, MAC, names=["ffmpeg"])


def test_load_pins_accepts_a_complete_pin(tmp_path):
    write_pins(tmp_path, "ffmpeg", sha256="a" * 64)
    [art] = load_pins(tmp_path, MAC, names=["ffmpeg"])
    assert art.name == "ffmpeg" and art.sha256 == "a" * 64 and art.kind == "archive"
    assert art.files == (
        PinnedFile(dest="ffmpeg/ffmpeg", sha256="b" * 64, archive_member="bin/ffmpeg"),
    )


@pytest.mark.parametrize("target", [MAC, WIN])
@pytest.mark.parametrize("name", ["ffmpeg", "yt-dlp", "python-runtime"])
def test_committed_pins_carry_no_placeholder(target, name):
    """The committed pins were filled from downloaded, re-hashed upstream releases."""
    data = json.loads((REPO / "packaging" / "pins" / f"{name}.json").read_text(encoding="utf-8"))
    assert not data["_status"].startswith("UNVERIFIED")
    assert load_pins(REPO / "packaging" / "pins", target, names=[name])


def test_committed_ytdlp_dest_matches_engine_asset_names():
    from frameflow.tools.ytdlp import YTDLP_ASSET_NAMES

    data = json.loads((REPO / "packaging/pins/yt-dlp.json").read_text(encoding="utf-8"))
    for target, platform in ((MAC, "darwin"), (WIN, "win32")):
        [f] = data["targets"][target]["files"]
        assert f["dest"] == f"tools/{YTDLP_ASSET_NAMES[platform]}"


# ---------------------------------------------------------------------- download_verified


def test_download_verified_accepts_matching_hash(tmp_path):
    data = b"payload"
    out = download_verified(
        "https://example.invalid/a",
        sha(data),
        tmp_path / "a.bin",
        opener=lambda u: io.BytesIO(data),
    )
    assert out.read_bytes() == data and not (tmp_path / "a.bin.part").exists()


def test_download_verified_deletes_partial_on_mismatch(tmp_path):
    with pytest.raises(HashMismatch):
        download_verified(
            "https://example.invalid/a",
            "0" * 64,
            tmp_path / "a.bin",
            opener=lambda u: io.BytesIO(b"x"),
        )
    assert list(tmp_path.iterdir()) == []


def test_download_verified_deletes_partial_on_stream_error(tmp_path):
    class Broken(io.BytesIO):
        def read(self, *_a):
            raise OSError("connection reset")

    with pytest.raises(OSError):
        download_verified(
            "https://example.invalid/a", "0" * 64, tmp_path / "a.bin", opener=lambda u: Broken()
        )
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "url,digest", [("http://example.invalid/a", "0" * 64), ("https://example.invalid/a", "TBD")]
)
def test_download_verified_refuses_plain_http_and_unpinned(tmp_path, url, digest):
    opener = CountingOpener(b"x")
    with pytest.raises(PinsInvalid):
        download_verified(url, digest, tmp_path / "a.bin", opener=opener)
    assert opener.calls == 0


# ------------------------------------------------------------------------ extract_members


@pytest.mark.parametrize(
    "name", ["../evil", "/abs/evil", "a/../../evil", "C:\\evil", "./C:/evil", "a/./D:x", "a/b:ads"]
)
def test_extract_members_rejects_traversal_and_symlink(tmp_path, name):
    arc = make_tar(tmp_path, {name: b"x"})
    with pytest.raises(UnsafeArchiveMember):
        extract_members(arc, {name: tmp_path / "out" / "evil"})
    link = make_tar_with_symlink(tmp_path, "ffmpeg", target="/etc/passwd")
    with pytest.raises(UnsafeArchiveMember):
        extract_members(link, {"ffmpeg": tmp_path / "out" / "ffmpeg"})
    assert not (tmp_path / "out").exists()


def test_extract_members_rejects_zip_symlink(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("ffmpeg")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "/etc/passwd")
    arc = tmp_path / "l.zip"
    arc.write_bytes(buf.getvalue())
    with pytest.raises(UnsafeArchiveMember):
        extract_members(arc, {"ffmpeg": tmp_path / "out" / "ffmpeg"})


def test_extract_members_reads_tar_and_zip(tmp_path):
    tar = make_tar(tmp_path, {"pkg/bin/ffmpeg": b"tar-bytes"})
    extract_members(tar, {"pkg/bin/ffmpeg": tmp_path / "t" / "ffmpeg"})
    assert (tmp_path / "t" / "ffmpeg").read_bytes() == b"tar-bytes"
    z = tmp_path / "z.zip"
    z.write_bytes(make_zip_bytes({"pkg\\bin\\ffprobe.exe": b"zip-bytes"}))
    extract_members(z, {"pkg/bin/ffprobe.exe": tmp_path / "z" / "ffprobe.exe"})
    assert (tmp_path / "z" / "ffprobe.exe").read_bytes() == b"zip-bytes"


def test_extract_members_missing_member_is_invalid_pin(tmp_path):
    arc = make_tar(tmp_path, {"a": b"x"})
    with pytest.raises(PinsInvalid, match="not found"):
        extract_members(arc, {"b": tmp_path / "out" / "b"})


# ---------------------------------------------------------------------------- extract_all


def test_extract_all_keeps_relative_inner_symlinks(tmp_path):
    path = tmp_path / "py.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        data = b"python"
        info = tarfile.TarInfo("python/bin/python3.12")
        info.size = len(data)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo("python/bin/python3")
        link.type = tarfile.SYMTYPE
        link.linkname = "python3.12"
        tar.addfile(link)
    extract_all(path, tmp_path / "out")
    assert (tmp_path / "out/python/bin/python3.12").read_bytes() == b"python"
    if sys.platform != "win32":
        assert (tmp_path / "out/python/bin/python3").resolve() == (
            tmp_path / "out/python/bin/python3.12"
        ).resolve()


@pytest.mark.parametrize("linkname", ["/etc/passwd", "../../outside", "../../../x"])
def test_extract_all_rejects_escaping_symlink_before_writing(tmp_path, linkname):
    path = tmp_path / "py.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        ok = tarfile.TarInfo("python/ok")
        ok.size = 1
        tar.addfile(ok, io.BytesIO(b"x"))
        link = tarfile.TarInfo("python/evil")
        link.type = tarfile.SYMTYPE
        link.linkname = linkname
        tar.addfile(link)
    with pytest.raises(UnsafeArchiveMember):
        extract_all(path, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_extract_all_rejects_member_nested_under_symlink(tmp_path):
    path = tmp_path / "py.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        link = tarfile.TarInfo("d/up")
        link.type = tarfile.SYMTYPE
        link.linkname = ".."
        tar.addfile(link)
        nested = tarfile.TarInfo("d/up/escape")
        nested.type = tarfile.SYMTYPE
        nested.linkname = "../x"
        tar.addfile(nested)
    with pytest.raises(UnsafeArchiveMember):
        extract_all(path, tmp_path / "out")


def test_extract_all_rejects_hardlink(tmp_path):
    path = tmp_path / "py.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        hard = tarfile.TarInfo("python/hard")
        hard.type = tarfile.LNKTYPE
        hard.linkname = "/etc/passwd"
        tar.addfile(hard)
    with pytest.raises(UnsafeArchiveMember):
        extract_all(path, tmp_path / "out")


# --------------------------------------------------------------------------- stage_artifact


def test_stage_artifact_verifies_each_extracted_file(tmp_path):
    arc_bytes = make_zip_bytes({"bin/ffmpeg": b"real"})
    art = PinnedArtifact(
        name="ffmpeg",
        version="1",
        url="https://example.invalid/f.zip",
        sha256=sha(arc_bytes),
        kind="archive",
        files=(
            PinnedFile(dest="ffmpeg/ffmpeg", archive_member="bin/ffmpeg", sha256=sha(b"other")),
        ),
        license="GPL-3.0-or-later",
        notice_members=(),
        source_url="https://example.invalid/src",
    )
    with pytest.raises(HashMismatch, match="ffmpeg/ffmpeg"):
        stage_artifact(
            art,
            cache_dir=tmp_path / "c",
            resources_dir=tmp_path / "r",
            opener=lambda u: io.BytesIO(arc_bytes),
        )
    assert not (tmp_path / "r" / "ffmpeg" / "ffmpeg").exists()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".stage-")] == []


def test_stage_artifact_places_files_and_notices(tmp_path):
    files = {"bin/ffmpeg": b"ff", "bin/ffprobe": b"fp"}
    arc_bytes = make_zip_bytes({**files, "LICENSE": b"GPL text"})
    art = ffmpeg_artifact(arc_bytes, files)
    art = PinnedArtifact(**{**art.__dict__, "notice_members": ("LICENSE",)})
    placed = stage_artifact(
        art,
        cache_dir=tmp_path / "c",
        resources_dir=tmp_path / "r",
        opener=CountingOpener(arc_bytes),
    )
    r = tmp_path / "r"
    assert (r / "ffmpeg/ffmpeg").read_bytes() == b"ff"
    assert (r / "ffmpeg/ffprobe").read_bytes() == b"fp"
    assert (r / "notices/ffmpeg/LICENSE").read_bytes() == b"GPL text"
    assert set(placed) == {r / "ffmpeg/ffmpeg", r / "ffmpeg/ffprobe", r / "notices/ffmpeg/LICENSE"}


def test_stage_reuses_cache_only_when_hash_matches(tmp_path):
    files = {"bin/ffmpeg": b"ff"}
    arc_bytes = make_zip_bytes(files)
    art = ffmpeg_artifact(arc_bytes, files)
    opener = CountingOpener(arc_bytes)
    kwargs = {"cache_dir": tmp_path / "c", "resources_dir": tmp_path / "r", "opener": opener}
    stage_artifact(art, **kwargs)
    assert opener.calls == 1
    stage_artifact(art, **kwargs)
    assert opener.calls == 1  # verified cache reused
    (tmp_path / "c" / art.sha256).write_bytes(b"corrupted")
    stage_artifact(art, **kwargs)
    assert opener.calls == 2  # corrupt cache re-downloaded
    assert (tmp_path / "c" / art.sha256).read_bytes() == arc_bytes


def test_stage_file_kind_copies_download(tmp_path):
    data = b"yt-dlp binary"
    art = PinnedArtifact(
        name="yt-dlp",
        version="2026.01.01",
        url="https://example.invalid/yt-dlp_macos",
        sha256=sha(data),
        kind="file",
        files=(PinnedFile(dest="tools/yt-dlp_macos", sha256=sha(data)),),
        license="Unlicense",
        notice_members=(),
        source_url="https://example.invalid/src",
    )
    stage_artifact(
        art, cache_dir=tmp_path / "c", resources_dir=tmp_path / "r", opener=CountingOpener(data)
    )
    assert (tmp_path / "r/tools/yt-dlp_macos").read_bytes() == data


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX mode bits")
def test_stage_sets_executable_bit_on_unix(tmp_path):
    files = {"bin/ffmpeg": b"ff"}
    arc_bytes = make_zip_bytes(files)
    stage_artifact(
        ffmpeg_artifact(arc_bytes, files),
        cache_dir=tmp_path / "c",
        resources_dir=tmp_path / "r",
        opener=CountingOpener(arc_bytes),
    )
    assert (tmp_path / "r/ffmpeg/ffmpeg").stat().st_mode & 0o111 != 0


def test_stage_extract_all_runtime(tmp_path):
    path = make_tar(tmp_path, {"python/bin/python3.12": b"py", "python/lib/os.py": b"#"})
    data = path.read_bytes()
    art = PinnedArtifact(
        name="python-runtime",
        version="3.12.8",
        url="https://example.invalid/cpython.tar.gz",
        sha256=sha(data),
        kind="archive",
        files=(
            PinnedFile(
                dest="runtime/python/bin/python3.12",
                archive_member="python/bin/python3.12",
                sha256=sha(b"py"),
            ),
        ),
        license="PSF-2.0",
        notice_members=(),
        source_url="https://example.invalid/src",
        extract_all_to="runtime",
    )
    placed = stage_artifact(
        art, cache_dir=tmp_path / "c", resources_dir=tmp_path / "r", opener=CountingOpener(data)
    )
    assert (tmp_path / "r/runtime/python/lib/os.py").read_bytes() == b"#"
    assert placed == [tmp_path / "r/runtime"]


# ------------------------------------------------------------------------------- fetch CLI


def _synthetic_pins(tmp_path: Path) -> tuple[Path, dict[str, bytes]]:
    ff = make_zip_bytes({"bin/ffmpeg": b"ff", "bin/ffprobe": b"fp"})
    yt = b"yt-dlp-bytes"
    blobs = {"https://example.invalid/ff.zip": ff, "https://example.invalid/yt-dlp_macos": yt}
    pins = tmp_path / "pins"
    pins.mkdir()
    common = {"source_url": "https://example.invalid/src"}
    (pins / "ffmpeg.json").write_text(
        json.dumps(
            {
                "name": "ffmpeg",
                "version": "7.1",
                "license": "GPL-3.0-or-later",
                **common,
                "targets": {
                    MAC: {
                        "url": "https://example.invalid/ff.zip",
                        "sha256": sha(ff),
                        "kind": "archive",
                        "files": [
                            {
                                "dest": "ffmpeg/ffmpeg",
                                "archive_member": "bin/ffmpeg",
                                "sha256": sha(b"ff"),
                            },
                            {
                                "dest": "ffmpeg/ffprobe",
                                "archive_member": "bin/ffprobe",
                                "sha256": sha(b"fp"),
                            },
                        ],
                    }
                },
            }
        )
    )
    (pins / "yt-dlp.json").write_text(
        json.dumps(
            {
                "name": "yt-dlp",
                "version": "2026.01.01",
                "license": "Unlicense",
                **common,
                "targets": {
                    MAC: {
                        "url": "https://example.invalid/yt-dlp_macos",
                        "sha256": sha(yt),
                        "kind": "file",
                        "files": [{"dest": "tools/yt-dlp_macos", "sha256": sha(yt)}],
                    }
                },
            }
        )
    )
    return pins, blobs


def _add_uv_pin(pins: Path, blobs: dict[str, bytes]) -> None:
    """Synthetic uv release archive, laid out like the upstream macOS tarball."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("uv-aarch64-apple-darwin/uv")
        info.size = len(b"uv-bytes")
        tar.addfile(info, io.BytesIO(b"uv-bytes"))
    blobs["https://example.invalid/uv.tar.gz"] = buf.getvalue()
    (pins / "uv.json").write_text(
        json.dumps(
            {
                "name": "uv",
                "version": "0.11.28",
                "license": "MIT OR Apache-2.0",
                "source_url": "https://example.invalid/uv",
                "targets": {
                    MAC: {
                        "url": "https://example.invalid/uv.tar.gz",
                        "sha256": sha(buf.getvalue()),
                        "kind": "archive",
                        "files": [
                            {
                                "dest": "tools/uv",
                                "archive_member": "uv-aarch64-apple-darwin/uv",
                                "sha256": sha(b"uv-bytes"),
                            }
                        ],
                    }
                },
            }
        )
    )


def test_fetch_refuses_cross_target(tmp_path):
    with pytest.raises(CrossTargetRefused):
        fetch(WIN, pins_dir=tmp_path, host=lambda: MAC)


def test_fetch_refuses_unverified_pins_without_network(tmp_path):
    pins = tmp_path / "pins"
    pins.mkdir()
    write_pins(pins, "ffmpeg", sha256="TBD")
    opener = CountingOpener(b"")
    with pytest.raises(PinsInvalid):
        fetch(
            MAC,
            pins_dir=pins,
            resources_dir=tmp_path / "r",
            cache_dir=tmp_path / "c",
            opener=opener,
            host=lambda: MAC,
        )
    assert opener.calls == 0 and not (tmp_path / "r").exists()


def test_fetch_writes_records_the_engine_verifies(tmp_path, sidecar_settings_factory):
    import dataclasses

    from frameflow.media.tools import resolve_ffmpeg_tools
    from frameflow.runtime import verify_ffmpeg_integrity

    pins, blobs = _synthetic_pins(tmp_path)
    _add_uv_pin(pins, blobs)
    r = tmp_path / "r"
    fetch(
        MAC,
        pins_dir=pins,
        resources_dir=r,
        cache_dir=tmp_path / "c",
        opener=lambda url: io.BytesIO(blobs[url]),
        host=lambda: MAC,
    )
    record = json.loads((r / "ffmpeg/PINS.json").read_text())
    assert record == {
        "version": "7.1",
        "ffmpeg": {"sha256": sha(b"ff")},
        "ffprobe": {"sha256": sha(b"fp")},
    }
    assert json.loads((r / "tools/yt-dlp.json").read_text()) == {
        "version": "2026.01.01",
        "sha256": sha(b"yt-dlp-bytes"),
    }
    assert (r / "tools/uv").read_bytes() == b"uv-bytes"
    if sys.platform != "win32":
        settings = dataclasses.replace(sidecar_settings_factory(tmp_path), ffmpeg_dir=r / "ffmpeg")
        assert verify_ffmpeg_integrity(resolve_ffmpeg_tools(settings), r / "ffmpeg") == "verified"


@pytest.fixture
def sidecar_settings_factory():
    from frameflow.config import SidecarSettings

    def make(root: Path) -> SidecarSettings:
        return SidecarSettings(
            app_data_dir=root / "app", api_token="t" * 40, allowed_origins=("tauri://localhost",)
        )

    return make


# ------------------------------------------------------- several archives for one target


def _split_ffmpeg_pins(tmp_path: Path) -> tuple[Path, dict[str, bytes]]:
    """FFmpeg published as two archives for one target (ffmpeg.zip and ffprobe.zip)."""
    ff = make_zip_bytes({"ffmpeg": b"ff"})
    fp = make_zip_bytes({"ffprobe": b"fp"})
    blobs = {"https://example.invalid/ffmpeg.zip": ff, "https://example.invalid/ffprobe.zip": fp}
    pins = tmp_path / "pins"
    pins.mkdir()
    entries = [
        {
            "url": url,
            "sha256": sha(blob),
            "kind": "archive",
            "files": [{"dest": f"ffmpeg/{tool}", "archive_member": tool, "sha256": sha(data)}],
        }
        for url, blob, tool, data in (
            ("https://example.invalid/ffmpeg.zip", ff, "ffmpeg", b"ff"),
            ("https://example.invalid/ffprobe.zip", fp, "ffprobe", b"fp"),
        )
    ]
    (pins / "ffmpeg.json").write_text(
        json.dumps(
            {
                "name": "ffmpeg",
                "version": "9.1",
                "license": "GPL-3.0-or-later",
                "source_url": "https://example.invalid/src",
                "targets": {MAC: entries},
            }
        )
    )
    return pins, blobs


def test_load_pins_accepts_several_archives_for_one_target(tmp_path):
    pins, _ = _split_ffmpeg_pins(tmp_path)
    artifacts = load_pins(pins, MAC, names=["ffmpeg"])
    assert [a.name for a in artifacts] == ["ffmpeg", "ffmpeg"]
    assert [f.dest for a in artifacts for f in a.files] == ["ffmpeg/ffmpeg", "ffmpeg/ffprobe"]


def test_load_pins_rejects_the_same_dest_in_two_archives(tmp_path):
    pins, _ = _split_ffmpeg_pins(tmp_path)
    data = json.loads((pins / "ffmpeg.json").read_text())
    data["targets"][MAC][1]["files"][0]["dest"] = "ffmpeg/ffmpeg"
    (pins / "ffmpeg.json").write_text(json.dumps(data))
    with pytest.raises(PinsInvalid, match="ffmpeg/ffmpeg"):
        load_pins(pins, MAC, names=["ffmpeg"])


@pytest.mark.parametrize("bad", [[], ["not-an-object"]])
def test_load_pins_rejects_an_empty_or_malformed_archive_list(tmp_path, bad):
    pins, _ = _split_ffmpeg_pins(tmp_path)
    data = json.loads((pins / "ffmpeg.json").read_text())
    data["targets"][MAC] = bad
    (pins / "ffmpeg.json").write_text(json.dumps(data))
    with pytest.raises(PinsInvalid):
        load_pins(pins, MAC, names=["ffmpeg"])


def test_fetch_merges_the_ffmpeg_record_across_archives(tmp_path):
    pins, blobs = _split_ffmpeg_pins(tmp_path)
    yt = b"yt-dlp-bytes"
    blobs["https://example.invalid/yt-dlp_macos"] = yt
    (pins / "yt-dlp.json").write_text(
        json.dumps(
            {
                "name": "yt-dlp",
                "version": "2026.01.01",
                "license": "Unlicense",
                "source_url": "https://example.invalid/src",
                "targets": {
                    MAC: {
                        "url": "https://example.invalid/yt-dlp_macos",
                        "sha256": sha(yt),
                        "kind": "file",
                        "files": [{"dest": "tools/yt-dlp_macos", "sha256": sha(yt)}],
                    }
                },
            }
        )
    )
    _add_uv_pin(pins, blobs)
    r = tmp_path / "r"
    fetch(
        MAC,
        pins_dir=pins,
        resources_dir=r,
        cache_dir=tmp_path / "c",
        opener=lambda url: io.BytesIO(blobs[url]),
        host=lambda: MAC,
    )
    assert json.loads((r / "ffmpeg/PINS.json").read_text()) == {
        "version": "9.1",
        "ffmpeg": {"sha256": sha(b"ff")},
        "ffprobe": {"sha256": sha(b"fp")},
    }
    assert (r / "ffmpeg/ffmpeg").read_bytes() == b"ff" and (
        r / "ffmpeg/ffprobe"
    ).read_bytes() == b"fp"


def test_committed_pins_are_real_for_both_targets():
    for target in (MAC, WIN):
        artifacts = load_pins(
            REPO / "packaging/pins", target, names=("ffmpeg", "yt-dlp", "uv", "python-runtime")
        )
        dests = {f.dest for a in artifacts for f in a.files}
        exe = ".exe" if target == WIN else ""
        assert {f"ffmpeg/ffmpeg{exe}", f"ffmpeg/ffprobe{exe}"} <= dests


def test_default_opener_sends_a_generic_user_agent(monkeypatch):
    """Some pinned hosts refuse urllib's default agent (HTTP 403)."""
    import urllib.request

    import pins

    seen = {}

    def fake_urlopen(request, timeout):
        seen["ua"] = request.get_header("User-agent")
        seen["url"] = request.full_url
        return io.BytesIO(b"")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    pins._urlopen("https://example.invalid/ffmpeg.zip")
    assert seen["url"] == "https://example.invalid/ffmpeg.zip"
    assert seen["ua"] and not seen["ua"].startswith("Python-urllib")


def test_uv_pin_loads_for_both_targets():
    for target, dest, member, digest in [
        (MAC, "tools/uv", "uv-aarch64-apple-darwin/uv",
         "0e71bad1f36bc9762cdecef1932f68ea3db541e45495c60dd474e1c860e21edf"),
        (WIN, "tools/uv.exe", "uv.exe",
         "533fe4044bc50b05ac89f4d07925597fdb5285369724e8986ecab356818f09ee"),
    ]:
        [artifact] = load_pins(REPO / "packaging/pins", target, names=("uv",))
        file = artifact.files[0]
        assert (artifact.version, artifact.kind, file.dest, file.archive_member, file.sha256) == (
            "0.11.28", "archive", dest, member, digest)
