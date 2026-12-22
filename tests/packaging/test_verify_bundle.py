import hashlib
import json
from pathlib import Path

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
    uv = resources / f"tools/uv{ext}"
    uv.write_bytes(b"uv")
    (pins / "uv.json").write_text(json.dumps({"name":"uv","version":"1","license":"MIT OR Apache-2.0","source_url":"https://example/uv","targets":{target:{"url":"https://example/uv","sha256":"a"*64,"kind":"archive","files":[{"dest":f"tools/uv{ext}","archive_member":"uv","sha256":digest(uv)}]}}}))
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
    return resources,pins


def test_verify_good_tree_and_hash_mismatch(tmp_path):
    resources,pins=good_tree(tmp_path,"aarch64-apple-darwin")
    assert verify_resources(resources,"aarch64-apple-darwin",pins) == []
    (resources/"ffmpeg/ffmpeg").write_bytes(b"tampered")
    assert any("ffmpeg/ffmpeg" in p and "sha256" in p for p in verify_resources(resources,"aarch64-apple-darwin",pins))


def test_verify_reports_missing_uv(tmp_path):
    resources, pins = good_tree(tmp_path, "aarch64-apple-darwin")
    (resources / "tools/uv").unlink()
    assert "tools/uv: missing" in verify_resources(resources, "aarch64-apple-darwin", pins)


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


def add_ml_bundle(resources: Path, target: str) -> Path:
    from ml_lock import ml_manifest

    ml = resources / "runtime/ml"
    (ml / "wheels").mkdir(parents=True)
    wheel = ml / "wheels/encodec-0.1.1-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    lock = "torch==2.15.0 \\\n    --hash=sha256:" + "b" * 64 + "\n"
    (ml / "requirements.lock.txt").write_text(lock)
    wheels = {wheel.name: hashlib.sha256(b"wheel").hexdigest()}
    manifest = ml_manifest(target=target, lock_text=lock, wheels=wheels, download_bytes=5)
    (ml / "manifest.json").write_text(json.dumps(manifest))
    return ml


def test_verify_accepts_a_consistent_ml_bundle(tmp_path):
    resources, pins = good_tree(tmp_path, "aarch64-apple-darwin")
    add_ml_bundle(resources, "aarch64-apple-darwin")
    assert verify_resources(resources, "aarch64-apple-darwin", pins) == []


def test_verify_rejects_tampered_ml_wheel_and_unhashed_lock(tmp_path):
    resources, pins = good_tree(tmp_path, "aarch64-apple-darwin")
    ml = add_ml_bundle(resources, "aarch64-apple-darwin")
    (ml / "wheels/encodec-0.1.1-py3-none-any.whl").write_bytes(b"tampered")
    problems = verify_resources(resources, "aarch64-apple-darwin", pins)
    assert "runtime/ml/wheels/encodec-0.1.1-py3-none-any.whl: sha256 mismatch" in problems
    assert "runtime/ml/manifest.json: lock_id does not match the lock and wheels" not in problems
    (ml / "requirements.lock.txt").write_text("torch==2.15.0\n")
    problems = verify_resources(resources, "aarch64-apple-darwin", pins)
    assert "runtime/ml/requirements.lock.txt: unhashed torch==2.15.0" in problems
    assert "runtime/ml/manifest.json: lock_id does not match the lock and wheels" in problems


def test_verify_rejects_ml_manifest_for_another_target(tmp_path):
    resources, pins = good_tree(tmp_path, "aarch64-apple-darwin")
    add_ml_bundle(resources, "x86_64-pc-windows-msvc")
    assert "runtime/ml/manifest.json: target mismatch" in verify_resources(resources, "aarch64-apple-darwin", pins)
