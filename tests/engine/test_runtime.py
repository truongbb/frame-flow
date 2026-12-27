import dataclasses
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from frameflow.media.tools import FfmpegTools, resolve_ffmpeg_tools
from frameflow.runtime import detect_runtime, ffmpeg_source, verify_ffmpeg_integrity

REPO = Path(__file__).resolve().parents[2]


def exe(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def make_exe(path: Path, content: bytes = b"#!/bin/sh\nexit 0\n") -> Path:
    path.write_bytes(content)
    path.chmod(0o755)
    return path


def write_pins(directory: Path, **files: bytes) -> None:
    pins: dict[str, object] = {"version": "7.1"}
    for name, content in files.items():
        pins[name] = {"sha256": hashlib.sha256(content).hexdigest()}
    (directory / "PINS.json").write_text(json.dumps(pins), encoding="utf-8")


def test_ffmpeg_dir_set_never_falls_back_to_path(tmp_path, monkeypatch, sidecar_settings):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    make_exe(fake_bin / exe("ffmpeg"))
    make_exe(fake_bin / exe("ffprobe"))
    monkeypatch.setenv("PATH", str(fake_bin))
    empty = tmp_path / "bundled"
    empty.mkdir()
    s = dataclasses.replace(sidecar_settings, ffmpeg_dir=empty)
    tools = resolve_ffmpeg_tools(s)
    assert tools == FfmpegTools(ffmpeg=None, ffprobe=None)
    assert ffmpeg_source(s, tools) == "missing"


def test_ffmpeg_source_bundled_and_path(tmp_path, monkeypatch, sidecar_settings):
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    make_exe(bundled / exe("ffmpeg"))
    make_exe(bundled / exe("ffprobe"))
    s = dataclasses.replace(sidecar_settings, ffmpeg_dir=bundled)
    assert ffmpeg_source(s, resolve_ffmpeg_tools(s)) == "bundled"

    on_path = tmp_path / "path"
    on_path.mkdir()
    make_exe(on_path / exe("ffmpeg"))
    make_exe(on_path / exe("ffprobe"))
    monkeypatch.setenv("PATH", str(on_path))
    unset = dataclasses.replace(sidecar_settings, ffmpeg_dir=None)
    assert ffmpeg_source(unset, resolve_ffmpeg_tools(unset)) == "path"


def test_integrity_verified_mismatch_unpinned(tmp_path, sidecar_settings):
    d = tmp_path / "ffmpeg"
    d.mkdir()
    ffmpeg = make_exe(d / exe("ffmpeg"), b"ffmpeg-bytes")
    make_exe(d / exe("ffprobe"), b"ffprobe-bytes")
    s = dataclasses.replace(sidecar_settings, ffmpeg_dir=d)
    tools = resolve_ffmpeg_tools(s)

    assert verify_ffmpeg_integrity(tools, None) == "unpinned"
    assert verify_ffmpeg_integrity(tools, d) == "unpinned"  # no PINS.json yet

    write_pins(d, ffmpeg=b"ffmpeg-bytes", ffprobe=b"ffprobe-bytes")
    assert verify_ffmpeg_integrity(tools, d) == "verified"

    ffmpeg.write_bytes(b"tampered")
    assert verify_ffmpeg_integrity(tools, d) == "mismatch"


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_integrity_covers_the_shared_libraries(tmp_path, monkeypatch, platform):
    from frameflow import runtime

    monkeypatch.setattr(runtime.sys, "platform", platform)
    suffix = ".exe" if platform == "win32" else ""
    names = [f"ffmpeg{suffix}", f"ffprobe{suffix}", "avcodec-63.dll"]
    for name in names:
        (tmp_path / name).write_bytes(name.encode())
    write_pins(tmp_path, **{n.removesuffix(".exe"): n.encode() for n in names})
    tools = FfmpegTools(ffmpeg=tmp_path / names[0], ffprobe=tmp_path / names[1])
    assert verify_ffmpeg_integrity(tools, tmp_path) == "verified"
    (tmp_path / "avcodec-63.dll").write_bytes(b"tampered")
    assert verify_ffmpeg_integrity(tools, tmp_path) == "mismatch"
    (tmp_path / "avcodec-63.dll").unlink()
    assert verify_ffmpeg_integrity(tools, tmp_path) == "mismatch"


def test_integrity_mismatch_when_listed_file_missing_or_pins_corrupt(tmp_path, sidecar_settings):
    d = tmp_path / "ffmpeg"
    d.mkdir()
    make_exe(d / exe("ffmpeg"), b"ffmpeg-bytes")
    write_pins(d, ffmpeg=b"ffmpeg-bytes", ffprobe=b"ffprobe-bytes")
    s = dataclasses.replace(sidecar_settings, ffmpeg_dir=d)
    assert verify_ffmpeg_integrity(resolve_ffmpeg_tools(s), d) == "mismatch"

    (d / "PINS.json").write_text("{not json", encoding="utf-8")
    assert verify_ffmpeg_integrity(resolve_ffmpeg_tools(s), d) == "mismatch"
    (d / "PINS.json").write_text(json.dumps({"version": "7.1"}), encoding="utf-8")
    assert verify_ffmpeg_integrity(resolve_ffmpeg_tools(s), d) == "mismatch"


def test_detect_runtime_mechanisms(monkeypatch):
    assert detect_runtime({}).mechanism == "dev"
    assert detect_runtime({"FRAMEFLOW_RUNTIME_MECHANISM": "pbs-uv"}).mechanism == "pbs-uv"
    assert detect_runtime({"FRAMEFLOW_RUNTIME_MECHANISM": "other"}).mechanism == "dev"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert detect_runtime({}).mechanism == "pyinstaller"


def test_detect_runtime_reports_python_identity():
    info = detect_runtime({})
    assert info.python_version.startswith("3.12.")
    assert info.executable == sys.executable


def test_detect_runtime_reports_utf8_mode():
    out = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-c",
            "from frameflow.runtime import detect_runtime; print(detect_runtime({}).utf8_mode)",
        ],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    assert out.strip() == "True"


def test_health_reports_runtime_and_ffmpeg_fields(api_client):
    b = api_client.get("/health").json()
    assert b["runtime"]["mechanism"] == "dev"
    assert isinstance(b["runtime"]["utf8_mode"], bool)
    assert b["ffmpeg_source"] in ("path", "missing", "bundled")
    assert b["ffmpeg_integrity"] in ("verified", "mismatch", "unpinned")


def test_probe_run_computes_integrity_before_complete(tmp_path, sidecar_settings):
    from frameflow.api.capabilities import CapabilityProbes

    d = tmp_path / "ffmpeg"
    d.mkdir()
    make_exe(d / exe("ffmpeg"), b"ffmpeg-bytes")
    make_exe(d / exe("ffprobe"), b"ffprobe-bytes")
    write_pins(d, ffmpeg=b"ffmpeg-bytes", ffprobe=b"other")
    probes = CapabilityProbes()
    assert probes.ffmpeg_integrity == "unpinned" and probes.complete is False
    probes.run(dataclasses.replace(sidecar_settings, ffmpeg_dir=d))
    assert probes.complete is True and probes.ffmpeg_integrity == "mismatch"


def test_engine_never_resolves_media_tools_or_spawns_sys_executable():
    root = REPO / "engine" / "frameflow"
    bad = []
    for f in root.rglob("*.py"):
        posix = f.as_posix()
        if posix.endswith("media/tools.py"):
            continue  # M2's single resolver
        if posix.endswith(("frameflow/runtime.py", "frameflow/bundle_env.py")):
            continue  # audited executable identity / resource discovery only
        t = f.read_text(encoding="utf-8")
        if re.search(r"which\(\s*[\"'](ffmpeg|ffprobe|yt-dlp)", t) or re.search(
            r"sys\.executable", t
        ):
            bad.append(str(f))
    assert bad == []
