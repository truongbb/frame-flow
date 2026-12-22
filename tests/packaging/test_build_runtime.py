from pathlib import Path

import pytest
from build_runtime import (
    BuildConfig,
    BuildConfigUndecided,
    CrossTargetRefused,
    TargetConfig,
    check_requirements_hashed,
    load_build_config,
    runtime_manifest,
    split_source_build_requirements,
)


def cfg(mechanism: str) -> BuildConfig:
    return BuildConfig(mechanism, f"Packaging mechanism: {mechanism}", (), {target: TargetConfig() for target in ("aarch64-apple-darwin", "x86_64-pc-windows-msvc")})


def test_undecided_mechanism_names_ledger(tmp_path: Path):
    path = tmp_path / "c.toml"
    path.write_text('[runtime]\nmechanism="undecided"\ndecision_ref=""\nextras=[]\n')
    with pytest.raises(BuildConfigUndecided, match="phase-1-feasibility-results"):
        load_build_config(path)


def test_decided_requires_exact_ref_and_known_extras(tmp_path: Path):
    path = tmp_path / "c.toml"
    path.write_text('[runtime]\nmechanism="pbs-uv"\ndecision_ref=""\nextras=["gpu"]\n')
    with pytest.raises(BuildConfigUndecided):
        load_build_config(path)
    path.write_text('[runtime]\nmechanism="pbs-uv"\ndecision_ref="Packaging mechanism: pbs-uv"\nextras=["gpu"]\n')
    with pytest.raises(ValueError, match="gpu"):
        load_build_config(path)


def test_requirements_hashes_and_manifest():
    text = "fastapi==1.0 --hash=sha256:" + "a" * 64 + "\nuvicorn==1.0\n"
    assert check_requirements_hashed(text) == ["uvicorn==1.0"]


def test_source_build_allowance_is_exact_and_hash_pinned():
    good = "antlr4-python3-runtime==4.9.3 --hash=sha256:" + "a" * 64 + "\n" + "encodec==0.1.1 --hash=sha256:" + "b" * 64 + "\nfastapi==1.0 --hash=sha256:" + "c" * 64 + "\n"
    wheel, source = split_source_build_requirements(good)
    assert "fastapi==1.0" in wheel
    assert "antlr4-python3-runtime==4.9.3" in source and "encodec==0.1.1" in source
    with pytest.raises(ValueError):
        split_source_build_requirements(good.replace("encodec==0.1.1", "encodec==0.1.2"))


def test_pyinstaller_tts_local_is_rejected_before_output_cleanup(tmp_path, monkeypatch):
    import build_runtime as module

    config = BuildConfig("pyinstaller", "Packaging mechanism: pyinstaller", ("tts-local",), {})
    resources = tmp_path / "resources"
    marker = resources / "runtime" / "keep"
    marker.parent.mkdir(parents=True)
    marker.write_text("keep")
    monkeypatch.setattr(module, "host_target", lambda: "aarch64-apple-darwin")
    with pytest.raises(BuildConfigUndecided, match="tts-local"):
        module.build_runtime(config, "aarch64-apple-darwin", repo_root=tmp_path, resources_dir=resources, build_dir=tmp_path / "build")
    assert marker.read_text() == "keep"
    for mechanism, target, argv0 in (("pyinstaller", "x86_64-pc-windows-msvc", "runtime/sidecar/frameflow-sidecar.exe"), ("pbs-uv", "aarch64-apple-darwin", "runtime/python/bin/python3"), ("pbs-uv", "x86_64-pc-windows-msvc", "runtime/python/python.exe")):
        manifest = runtime_manifest(cfg(mechanism), target, "0.1.0")
        assert manifest["sidecar_argv"][0] == argv0 and manifest["bundled_tools_dir"] == "tools"


def test_runtime_manifest_pbs_utf8_and_cross_target(monkeypatch):
    assert runtime_manifest(cfg("pbs-uv"), "x86_64-pc-windows-msvc", "0.1.0")["sidecar_argv"][1:6] == ["-I", "-B", "-X", "utf8", "-m"]
    monkeypatch.setattr("build_runtime.host_target", lambda: "aarch64-apple-darwin")
    from build_runtime import build_runtime
    with pytest.raises(CrossTargetRefused):
        build_runtime(cfg("pbs-uv"), "x86_64-pc-windows-msvc", repo_root=Path("."), resources_dir=Path("r"), build_dir=Path("b"))


def test_bundled_python_import_keeps_signed_resources_unchanged(tmp_path):
    import subprocess
    import sys

    module = tmp_path / "signed_module.py"
    module.write_text("answer = 42\n")
    manifest = runtime_manifest(cfg("pbs-uv"), "aarch64-apple-darwin", "0.1.0")
    flags = manifest["sidecar_argv"][1:-2]
    subprocess.run(
        [sys.executable, *flags, "-c", f"import sys; sys.path.insert(0, {str(tmp_path)!r}); import signed_module; assert signed_module.answer == 42"],
        check=True,
    )
    assert sorted(p.name for p in tmp_path.iterdir()) == ["signed_module.py"]


@pytest.mark.parametrize("resources_relative,build_relative", [("resources", "."), ("resources", "resources"), ("resources", "resources/runtime/build"), ("build/resources", "build"), (".", "build")])
def test_build_pipeline_rejects_overlapping_output_paths(tmp_path, monkeypatch, resources_relative, build_relative):
    import build_runtime as module
    monkeypatch.setattr(module, "host_target", lambda: "aarch64-apple-darwin")
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs/phase-1-feasibility-results.md").write_text("Packaging mechanism: pbs-uv\n")
    resources = repo / resources_relative
    sentinel = resources / "runtime/existing"
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    sentinel.write_bytes(b"keep")
    with pytest.raises(ValueError, match="separate descendants"):
        module.build_runtime(cfg("pbs-uv"), "aarch64-apple-darwin", repo_root=repo, resources_dir=resources, build_dir=repo / build_relative)
    assert sentinel.read_bytes() == b"keep"


@pytest.mark.parametrize("mechanism", ["pyinstaller", "pbs-uv"])
def test_build_pipeline_stages_hashed_install_wheel_and_manifest(tmp_path, monkeypatch, mechanism):
    import json
    import subprocess
    import zipfile
    from types import SimpleNamespace

    import build_runtime as module

    repo = tmp_path / "repo"
    resources = repo / "resources"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs/phase-1-feasibility-results.md").write_text(f"Packaging mechanism: {mechanism}\n")
    (repo / "pyproject.toml").write_text('[project]\nversion="0.1.0"\n')
    (repo / "packaging/pyinstaller").mkdir(parents=True)
    (repo / "packaging/pyinstaller/requirements-pyinstaller.txt").write_text("pyinstaller==6.0 --hash=sha256:" + "a" * 64)
    (repo / "engine/frameflow/db/migrations").mkdir(parents=True)
    (repo / "engine/frameflow/db/migrations/0001_core.sql").write_text("SELECT 1;")
    (resources / "ffmpeg").mkdir(parents=True)
    (resources / "ffmpeg/ffmpeg").write_text("fake ffmpeg")
    commands = []
    monkeypatch.setattr(module, "host_target", lambda: "aarch64-apple-darwin")
    pins = [SimpleNamespace(name=name, version="1", license="test", source_url="https://example/source") for name in ("ffmpeg", "yt-dlp", "python-runtime")]
    monkeypatch.setattr(module, "load_pins", lambda *a, **kw: pins)
    def stage(artifact, *, cache_dir, resources_dir):
        python = resources_dir / "runtime/python/bin/python3"
        python.parent.mkdir(parents=True)
        python.write_text("fake python")
    monkeypatch.setattr(module, "stage_artifact", stage)
    monkeypatch.setattr(module, "collect_package_notices", lambda python: [])
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout="ffmpeg version 1\nconfiguration: --enable-gpl\n"))
    def run(args, repo_root, *, env=None):
        commands.append(args)
        if args[:2] == ["uv", "export"]:
            Path(args[args.index("-o") + 1]).write_text("fastapi==1 --hash=sha256:" + "a" * 64)
        elif args[:2] == ["uv", "build"]:
            dist = Path(args[args.index("--out-dir") + 1]); dist.mkdir()
            with zipfile.ZipFile(dist / "frameflow-0.1.0-py3-none-any.whl", "w") as archive:
                for name in ("frameflow/db/migrations/0001_core.sql", "frameflow/media/render/fonts/NotoSans-Regular.ttf", "frameflow/media/render/fonts/OFL.txt"):
                    archive.writestr(name, b"test resource")
        elif "PyInstaller" in args:
            executable = resources / "runtime/sidecar/frameflow-sidecar"
            executable.parent.mkdir(parents=True)
            executable.write_text("fake frozen executable")
    monkeypatch.setattr(module, "_run", run)
    ml_calls = []
    monkeypatch.setattr(module, "stage_ml_bundle", lambda **kw: ml_calls.append(kw))
    manifest = module.build_runtime(cfg(mechanism), "aarch64-apple-darwin", repo_root=repo, resources_dir=resources, build_dir=repo / "build")
    assert json.loads(manifest.read_text())["mechanism"] == mechanism
    # Minimal pbs-uv builds ship the ML lock; PyInstaller cannot carry the ML set at all.
    assert [c["base_requirements"] for c in ml_calls] == (["fastapi==1 --hash=sha256:" + "a" * 64] if mechanism == "pbs-uv" else [])
    assert any("--require-hashes" in command for command in commands)
    assert any("--no-deps" in command and any(str(value).endswith(".whl") for value in command) for command in commands)
    assert "FFmpeg" in (resources / "THIRD_PARTY_NOTICES.txt").read_text()


def test_adhoc_sign_signs_only_unsigned_macho(tmp_path: Path):
    """Wheels ship some universal .so files without a signature; codesign them ad hoc."""
    import subprocess

    from build_runtime import adhoc_sign_unsigned_macho

    signed = tmp_path / "a/signed.so"
    unsigned = tmp_path / "b/unsigned.so"
    text = tmp_path / "c/readme.txt"
    for path, data in ((signed, b"\xcf\xfa\xed\xfe..."), (unsigned, b"\xca\xfe\xba\xbe..."), (text, b"hello")):
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        ok = not (args[:2] == ["codesign", "--verify"] and args[-1] == str(unsigned))
        return subprocess.CompletedProcess(args, 0 if ok else 1, "", "")

    assert adhoc_sign_unsigned_macho(tmp_path, run=run) == [unsigned]
    assert ["codesign", "--force", "--sign", "-", str(unsigned)] in calls
    assert not any(str(text) in c for c in calls)
    assert not any(c[:2] == ["codesign", "--force"] and c[-1] == str(signed) for c in calls)


def test_repository_build_config_defaults_to_minimal_runtime():
    root = Path(__file__).resolve().parents[2]
    config = load_build_config(root / "packaging" / "build-config.toml")
    import build_runtime

    assert config.extras == ()
    assert set(build_runtime.ALLOWED_EXTRAS) == {"ocr", "asr", "separation", "providers", "tts-local"}


def test_ml_build_profile_is_explicit():
    root = Path(__file__).resolve().parents[2]
    config = load_build_config(root / "packaging" / "build-config.ml.toml")

    assert config.extras == ("ocr", "asr", "separation", "tts-local")


def test_local_voice_extra_overrides_unused_upstream_dependencies():
    import tomllib

    root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    extra = project["project"]["optional-dependencies"]["tts-local"]
    assert "f5-tts==1.2.0" in extra
    overrides = project["tool"]["uv"]["override-dependencies"]
    removed = {o.split(";")[0].strip() for o in overrides if "python_version < '3'" in o}
    assert removed == {"gradio", "bitsandbytes", "torchcodec", "transformers-stream-generator"}
    lock = (root / "uv.lock").read_text(encoding="utf-8")
    for name in removed:
        assert f'[[package]]\nname = "{name}"' not in lock


def test_stage_ml_bundle_writes_lock_wheels_and_manifest(tmp_path, monkeypatch):
    import hashlib
    import json

    import build_runtime as module

    a, b = "a" * 64, "b" * 64
    repo, resources, build = tmp_path / "repo", tmp_path / "repo/resources", tmp_path / "repo/build"
    repo.mkdir()
    sdists = {
        name: (f"https://x/{name}-{version}.tar.gz", hashlib.sha256(name.encode()).hexdigest())
        for name, version in module.SOURCE_BUILD_PACKAGES.items()
    }
    (repo / "uv.lock").write_text(
        "".join(
            f'[[package]]\nname = "{name}"\nversion = "{module.SOURCE_BUILD_PACKAGES[name]}"\n'
            f'sdist = {{ url = "{url}", hash = "sha256:{digest}", size = 1 }}\n'
            for name, (url, digest) in sdists.items()
        )
        + '[[package]]\nname = "torch"\nversion = "2.15.0"\nwheels = [\n'
        + '    { url = "https://x/torch-2.15.0-cp312-cp312-macosx_11_0_arm64.whl", hash = "sha256:' + b + '", size = 1000 },\n]\n'
    )
    base = f"fastapi==1 \\\n    --hash=sha256:{a}\n"
    full = base + f"torch==2.15.0 \\\n    --hash=sha256:{b}\n" + "".join(
        f"{name}=={version} \\\n    --hash=sha256:{sdists[name][1]}\n"
        for name, version in module.SOURCE_BUILD_PACKAGES.items()
    )
    commands, downloads = [], []

    def run(args, repo_root, *, env=None):
        commands.append(args)
        if args[:2] == ["uv", "export"]:
            Path(args[args.index("-o") + 1]).write_text(full)
        elif args[:2] == ["uv", "build"]:
            out = Path(args[args.index("--out-dir") + 1])
            out.mkdir(parents=True, exist_ok=True)
            stem = Path(args[-1]).name.removesuffix(".tar.gz")
            (out / f"{stem}-py3-none-any.whl").write_bytes(stem.encode())

    def download(url, sha, dest, **kw):
        downloads.append((url, sha))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"sdist")
        return dest

    monkeypatch.setattr(module, "_run", run)
    monkeypatch.setattr(module, "download_verified", download)
    manifest_path = module.stage_ml_bundle(
        repo_root=repo, resources_dir=resources, build_dir=build,
        target="aarch64-apple-darwin", base_requirements=base,
    )
    ml = resources / "runtime/ml"
    manifest = json.loads(manifest_path.read_text())
    lock = (ml / "requirements.lock.txt").read_text()
    assert manifest_path == ml / "manifest.json"
    assert "torch==2.15.0" in lock and "fastapi" not in lock and "encodec" not in lock
    assert sorted(manifest["wheels"]) == sorted(p.name for p in (ml / "wheels").glob("*.whl")) and len(manifest["wheels"]) == 2
    assert all(hashlib.sha256((ml / "wheels" / n).read_bytes()).hexdigest() == h for n, h in manifest["wheels"].items())
    assert manifest["download_bytes"] == 1000 + sum((ml / "wheels" / n).stat().st_size for n in manifest["wheels"])
    assert sorted(downloads) == sorted(sdists.values())
    export = next(c for c in commands if c[:2] == ["uv", "export"])
    assert [export[i + 1] for i, v in enumerate(export) if v == "--extra"] == ["ocr", "asr", "separation", "tts-local"]
    assert all("--build-constraints" in c for c in commands if c[:2] == ["uv", "build"])
