import hashlib
import json
from pathlib import Path

import pytest
from build_runtime import BuildConfig, TargetConfig, runtime_manifest
from verify_bundle import scrubbed_env, verify_resources


def good_tree(tmp_path: Path, target: str):
    resources, pins = tmp_path / "resources", tmp_path / "pins"
    (resources / "runtime/sidecar").mkdir(parents=True)
    (resources / "ffmpeg").mkdir(); (resources / "tools").mkdir(); pins.mkdir()
    sidecar = resources / "runtime/sidecar" / ("frameflow-sidecar.exe" if target.startswith("x86") else "frameflow-sidecar")
    sidecar.write_bytes(b"sidecar")
    if not target.startswith("x86"): sidecar.chmod(0o755)
    ff = resources / "ffmpeg/ffmpeg"; fp = resources / "ffmpeg/ffprobe"; yt = resources / "tools/yt-dlp_macos"
    for p in (ff, fp, yt): p.write_bytes(p.name.encode())
    def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
    ext = ".exe" if target.startswith("x86") else ""
    if ext:
        ff = resources / "ffmpeg/ffmpeg.exe"; fp = resources / "ffmpeg/ffprobe.exe"; yt = resources / "tools/yt-dlp.exe"
        for p in (ff, fp, yt): p.write_bytes(p.name.encode())
    (pins / "ffmpeg.json").write_text(json.dumps({"name":"ffmpeg","version":"1","license":"GPL","source_url":"https://example/ff","targets":{target:{"url":"https://example/ff","sha256":"a"*64,"kind":"archive","files":[{"dest":f"ffmpeg/ffmpeg{ext}","archive_member":"x","sha256":digest(ff)},{"dest":f"ffmpeg/ffprobe{ext}","archive_member":"y","sha256":digest(fp)}]}}}))
    (pins / "yt-dlp.json").write_text(json.dumps({"name":"yt-dlp","version":"1","license":"Unlicense","source_url":"https://example/yt","targets":{target:{"url":"https://example/yt","sha256":"a"*64,"kind":"file","files":[{"dest":f"tools/yt-dlp{ext if ext else '_macos'}","sha256":digest(yt)}]}}}))
    config=BuildConfig("pbs-uv","Packaging mechanism: pbs-uv",(),{target:TargetConfig()})
    python = resources / ("runtime/python/python.exe" if target.startswith("x86") else "runtime/python/bin/python3")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"python")
    python.chmod(0o755)
    (pins / "python-runtime.json").write_text(json.dumps({"name":"python-runtime","version":"1","license":"PSF-2.0","source_url":"https://example/python","targets":{target:{"url":"https://example/python","sha256":"a"*64,"kind":"archive","extract_all_to":"runtime","files":[{"dest":python.relative_to(resources).as_posix(),"archive_member":"python","sha256":digest(python)}]}}}))
    (resources / "runtime/manifest.json").write_text(json.dumps(runtime_manifest(config,target,"1")))
    (resources / "ffmpeg/PINS.json").write_text(json.dumps({"version":"1", "ffmpeg":{"sha256":digest(ff)}, "ffprobe":{"sha256":digest(fp)}}))
    (resources / "tools/yt-dlp.json").write_text(json.dumps({"version":"1", "sha256":digest(yt)}))
    (resources / "THIRD_PARTY_NOTICES.txt").write_text("FFmpeg yt-dlp Python configuration:")
    isolated = resources / "runtime/isolated"
    isolated.mkdir(parents=True)
    (isolated / "vieneu.lock.txt").write_text("vieneu==3.9.0 --hash=sha256:" + "a" * 64)
    if target.startswith("x86"):
        (resources / "runtime/on-demand").mkdir(parents=True)
        (resources / "runtime/on-demand/gpu-cuda.lock.txt").write_text(
            "nvidia-cublas-cu12==12.9.1.4 --hash=sha256:" + "a" * 64
        )
    return resources,pins


def test_verify_good_tree_and_hash_mismatch(tmp_path):
    resources,pins=good_tree(tmp_path,"aarch64-apple-darwin")
    assert verify_resources(resources,"aarch64-apple-darwin",pins) == []
    (resources/"ffmpeg/ffmpeg").write_bytes(b"tampered")
    assert any("ffmpeg/ffmpeg" in p and "sha256" in p for p in verify_resources(resources,"aarch64-apple-darwin",pins))


def test_windows_pbs_bundle_requires_the_gpu_pack_lock(tmp_path):
    target = "x86_64-pc-windows-msvc"
    resources, pins = good_tree(tmp_path, target)
    lock = resources / "runtime/on-demand/gpu-cuda.lock.txt"
    lock.unlink()
    assert f"{lock.relative_to(resources).as_posix()}: missing" in verify_resources(resources, target, pins)
    lock.write_text("nvidia-cublas-cu12==12.9.1.4 --hash=sha256:" + "a" * 64)
    assert verify_resources(resources, target, pins) == []


def test_scrubbed_env_drops_python_path(tmp_path):
    env=scrubbed_env({"PATH":"/bad","PYTHONPATH":"/x","HOME":"/Users/u"},target="aarch64-apple-darwin",resources=tmp_path,app_data=tmp_path/"ad",models_dir=tmp_path/"m",token="t"*43)
    assert env["PATH"] == "/usr/bin:/bin:/usr/sbin:/sbin" and "PYTHONPATH" not in env


def test_pbs_verifies_tampered_python_runtime(tmp_path):
    resources, pins = good_tree(tmp_path, "aarch64-apple-darwin")
    pin = pins / "python-runtime.json"
    python = resources / "runtime/python/bin/python3"
    digest = hashlib.sha256(python.read_bytes()).hexdigest()
    pin.write_text(json.dumps({"name": "python-runtime", "version": "1", "license": "PSF-2.0", "source_url": "https://example/python", "targets": {"aarch64-apple-darwin": {"url": "https://example/python", "sha256": "a" * 64, "kind": "archive", "extract_all_to": "runtime", "files": [{"dest": "runtime/python/bin/python3", "archive_member": "python", "sha256": digest}]}}}))
    (resources / "runtime/python/bin/python3").write_bytes(b"tampered")
    from verify_bundle import verify_resources
    problems = verify_resources(resources, "aarch64-apple-darwin", pins)
    assert any("runtime/python/bin/python3" in problem and "sha256" in problem for problem in problems)


def test_verify_accepts_ffmpeg_split_across_two_archives(tmp_path):
    resources, pins = good_tree(tmp_path, "aarch64-apple-darwin")
    data = json.loads((pins / "ffmpeg.json").read_text())
    entry = data["targets"]["aarch64-apple-darwin"]
    first, second = dict(entry, files=entry["files"][:1]), dict(entry, files=entry["files"][1:])
    data["targets"]["aarch64-apple-darwin"] = [first, second]
    (pins / "ffmpeg.json").write_text(json.dumps(data))
    assert verify_resources(resources, "aarch64-apple-darwin", pins) == []
    (resources / "ffmpeg/ffprobe").write_bytes(b"tampered")
    assert any("ffmpeg/ffprobe" in p for p in verify_resources(resources, "aarch64-apple-darwin", pins))


def test_python_cookie_modules_are_allowed_but_cookie_credentials_are_not(tmp_path):
    resources, pins = good_tree(tmp_path, "aarch64-apple-darwin")
    for module in (
        "runtime/python/lib/python3.12/http/cookies.py",
        "runtime/python/lib/python3.12/http/__pycache__/cookies.cpython-312.pyc",
        "runtime/python/lib/python3.12/site-packages/pip/_vendor/requests/cookies.py",
    ):
        (resources / module).parent.mkdir(parents=True, exist_ok=True)
        (resources / module).write_bytes(b"# stdlib module")
    assert verify_resources(resources, "aarch64-apple-darwin", pins) == []
    for secret in ("tools/cookies.txt", "credentials/bilibili.cookies.enc"):
        (resources / secret).parent.mkdir(parents=True, exist_ok=True)
        (resources / secret).write_bytes(b"secret")
    problems = verify_resources(resources, "aarch64-apple-darwin", pins)
    assert {p for p in problems if p.startswith("forbidden file")} == {
        "forbidden file: tools/cookies.txt",
        "forbidden file: credentials/bilibili.cookies.enc",
    }


def test_main_passes_an_absolute_resources_path_to_smoke_launch(tmp_path, monkeypatch):
    """The smoke launch runs with cwd=resources, so a relative argv0 would not resolve."""
    import verify_bundle

    good_tree(tmp_path, "aarch64-apple-darwin")
    seen = {}

    def fake_smoke(resources, target):
        seen["resources"] = resources
        return verify_bundle.SmokeResult({}, {}, 1, ["stop"])

    monkeypatch.setattr(verify_bundle, "smoke_launch", fake_smoke)
    monkeypatch.setattr(verify_bundle, "verify_macos_signatures", lambda resources: [])
    monkeypatch.chdir(tmp_path)
    verify_bundle.main(["--target", "aarch64-apple-darwin", "--resources", "resources", "--pins", "pins"])
    assert seen["resources"].is_absolute() and seen["resources"] == (tmp_path / "resources").resolve()


@pytest.mark.parametrize("target", ["aarch64-apple-darwin", "x86_64-pc-windows-msvc"])
def test_verify_requires_isolated_vieneu_lock(tmp_path, target):
    resources, pins = good_tree(tmp_path, target)
    assert "runtime/isolated/vieneu.lock.txt: missing" not in verify_resources(resources, target, pins)
    (resources / "runtime/isolated/vieneu.lock.txt").unlink()
    assert "runtime/isolated/vieneu.lock.txt: missing" in verify_resources(resources, target, pins)


def test_verify_covers_the_libraries_shared_by_the_windows_programs(tmp_path):
    from fetch_pinned import write_ffmpeg_pins
    from pins import load_pins

    target = "x86_64-pc-windows-msvc"
    resources, pins = good_tree(tmp_path, target)
    dll = resources / "ffmpeg/avcodec-63.dll"
    dll.write_bytes(b"library")
    data = json.loads((pins / "ffmpeg.json").read_text())
    data["targets"][target]["files"].append(
        {"dest": "ffmpeg/avcodec-63.dll", "archive_member": "z", "sha256": hashlib.sha256(b"library").hexdigest()}
    )
    (pins / "ffmpeg.json").write_text(json.dumps(data))
    assert any("PINS.json" in p for p in verify_resources(resources, target, pins))
    record = json.loads(write_ffmpeg_pins(load_pins(pins, target, names=["ffmpeg"]), resources).read_text())
    assert set(record) == {"version", "ffmpeg", "ffprobe", "avcodec-63.dll"}
    assert verify_resources(resources, target, pins) == []
    dll.unlink()
    assert verify_resources(resources, target, pins) == ["ffmpeg/avcodec-63.dll: missing"]


def test_windows_installer_removes_the_files_of_the_old_version():
    tauri = Path(__file__).resolve().parents[2] / "apps/desktop/src-tauri"
    nsis = json.loads((tauri / "tauri.bundle.conf.json").read_text())["bundle"]["windows"]["nsis"]
    hooks = (tauri / nsis["installerHooks"]).read_text()
    for hook in ("NSIS_HOOK_PREINSTALL", "NSIS_HOOK_PREUNINSTALL"):
        assert f"!macro {hook}\n  !insertmacro FRAMEFLOW_REMOVE_OLD_FILES\n" in hooks
    # The user's projects, settings and models are in the app data folders.
    assert "APPDATA" not in hooks
