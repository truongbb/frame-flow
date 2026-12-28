from pathlib import Path

import pytest
from build_runtime import (
    BuildConfig,
    BuildConfigUndecided,
    CrossTargetRefused,
    TargetConfig,
    check_requirements_hashed,
    compile_python,
    load_build_config,
    prune_python,
    runtime_manifest,
    split_source_build_requirements,
    verify_wheel_resources,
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
        (resources_dir / "runtime/python/lib/python3.12/idlelib").mkdir(parents=True)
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
    manifest = module.build_runtime(cfg(mechanism), "aarch64-apple-darwin", repo_root=repo, resources_dir=resources, build_dir=repo / "build")
    assert json.loads(manifest.read_text())["mechanism"] == mechanism
    assert any("--require-hashes" in command for command in commands)
    assert any("--no-deps" in command and any(str(value).endswith(".whl") for value in command) for command in commands)
    assert "FFmpeg" in (resources / "THIRD_PARTY_NOTICES.txt").read_text()
    if mechanism == "pbs-uv":
        assert not (resources / "runtime/python/lib/python3.12/idlelib").exists()
        # Bytecode is made last, once every package is in place.
        assert "compileall" in commands[-1]


@pytest.mark.parametrize("windows", [False, True])
def test_prune_python_keeps_everything_the_app_runs(tmp_path: Path, windows):
    lib = "Lib" if windows else "lib/python3.12"
    keep = [f"{lib}/json/__init__.py", f"{lib}/site-packages/pip/__init__.py", f"{lib}/site-packages/anyio/test/x.py"]
    drop = [f"{lib}/idlelib/a.py", f"{lib}/tkinter/a.py", f"{lib}/ensurepip/a.whl", f"{lib}/turtle.py", "include/Python.h"]
    if windows:
        keep += ["python.exe", "python312.dll", "DLLs/_ssl.pyd", "DLLs/libcrypto-3.dll"]
        drop += ["tcl/tcl8.6/init.tcl", "DLLs/_tkinter.pyd", "DLLs/tcl86t.dll", "DLLs/tk86t.dll", "libs/python312.lib"]
    else:
        keep += ["bin/python3", "lib/libpython3.12.dylib", f"{lib}/lib-dynload/_ssl.cpython-312-darwin.so"]
        drop += ["bin/python", "bin/python3.12", "bin/idle3", "lib/libtcl9.0.dylib", "lib/tk9.0/tk.tcl", "lib/itcl4.3.9/x"]
    for name in keep + drop:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"1234")
    assert prune_python(tmp_path, windows=windows) == 4 * len(drop)
    left = {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()}
    assert left == set(keep)


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="the macOS archive has links")
def test_prune_python_leaves_one_real_interpreter(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "lib/python3.12").mkdir(parents=True)
    (bin_dir / "python3.12").write_bytes(b"binary")
    for name in ("python", "python3"):
        (bin_dir / name).symlink_to("python3.12")
    prune_python(tmp_path, windows=False)
    assert [p.name for p in bin_dir.iterdir()] == ["python3"]
    assert not (bin_dir / "python3").is_symlink() and (bin_dir / "python3").read_bytes() == b"binary"


def test_prune_python_refuses_a_folder_that_is_not_python(tmp_path: Path):
    with pytest.raises(ValueError, match="No Python library folder"):
        prune_python(tmp_path, windows=False)


def test_shipped_bytecode_stays_valid_when_an_installer_changes_file_times(tmp_path: Path):
    import os
    import subprocess
    import sys

    lib = tmp_path / "lib/python3.12"
    (lib / "site-packages/pip").mkdir(parents=True)
    module = lib / "thing.py"
    module.write_text("VALUE = 'from source'\n")
    (lib / "site-packages/pip/x.py").write_text("")
    compile_python(Path(sys.executable), tmp_path, windows=False)
    [cached] = lib.rglob("*.pyc")
    module.write_text("raise SystemExit('compiled again')\n")
    os.utime(module, (1, 1))
    out = subprocess.run(
        [sys.executable, "-B", "-c", f"import sys; sys.path.insert(0, {str(lib)!r}); import thing; print(thing.VALUE)"],
        capture_output=True, text=True, check=False,
    )
    assert out.stdout.strip() == "from source", out.stderr
    assert cached.parent.name == "__pycache__"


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


def test_repository_build_config_installs_local_voice_extra_lazily():
    root = Path(__file__).resolve().parents[2]
    config = load_build_config(root / "packaging" / "build-config.toml")
    import build_runtime

    assert "tts-local" in config.lazy_extras and "tts-local" in build_runtime.ALLOWED_EXTRAS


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


def test_windows_bytecode_stays_within_the_path_limit(tmp_path: Path):
    import sys

    import build_runtime as module

    root = tmp_path / "runtime/python"
    deep = root / "Lib/site-packages" / "/".join(["nested_package_name"] * 5)
    deep.mkdir(parents=True)
    (deep / "a_module_with_a_rather_long_name.py").write_text("")
    (root / "Lib/short.py").write_text("")
    compile_python(Path(sys.executable), root, windows=True)
    cached = [p.relative_to(tmp_path).as_posix() for p in root.rglob("*.pyc")]
    assert [Path(p).name.split(".")[0] for p in cached] == ["short"]
    assert all(len(p) <= module.WINDOWS_MAX_REL_PATH for p in cached)


def test_wheel_must_carry_every_bundled_font_weight(tmp_path: Path):
    """A subtitle weight whose face is missing from the wheel would silently fall back to another."""
    import zipfile

    repo = Path(__file__).resolve().parents[2]
    fonts = sorted((repo / "engine/frameflow/media/render/fonts").glob("*.ttf"))
    assert len(fonts) == 9
    names = [f"frameflow/media/render/fonts/{f.name}" for f in fonts] + ["frameflow/media/render/fonts/OFL.txt"]
    names += [f"frameflow/db/migrations/{m.name}" for m in (repo / "engine/frameflow/db/migrations").glob("*.sql")]
    wheel = tmp_path / "ok.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name in names:
            archive.writestr(name, b"x")
    verify_wheel_resources(wheel, repo)
    short = tmp_path / "short.whl"
    with zipfile.ZipFile(short, "w") as archive:
        for name in names:
            if "Black" not in name:
                archive.writestr(name, b"x")
    with pytest.raises(ValueError, match="NotoSans-Black.ttf"):
        verify_wheel_resources(short, repo)
