"""Windows gets ONNX Runtime's DirectML build and an on-demand cuBLAS pack; macOS keeps plain ONNX Runtime."""

import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
from build_runtime import (
    BuildConfig,
    TargetConfig,
    load_build_config,
    requirement_names,
    subtract_requirements,
)

ROOT = Path(__file__).resolve().parents[2]
WINDOWS, MAC = "x86_64-pc-windows-msvc", "aarch64-apple-darwin"
HASH = " \\\n    --hash=sha256:" + "a" * 64 + "\n"


def _lock_packages() -> dict[str, dict]:
    with open(ROOT / "uv.lock", "rb") as fh:
        return {p["name"]: p for p in tomllib.load(fh)["package"]}


def test_uv_lock_swaps_onnxruntime_for_the_directml_build_only_on_windows():
    packages = _lock_packages()
    assert packages["onnxruntime-directml"]["version"] == "1.24.4"
    wheels = [w["url"].rsplit("/", 1)[-1] for w in packages["onnxruntime-directml"]["wheels"]]
    assert any("cp312-cp312-win_amd64" in w for w in wheels)
    for consumer in ("rapidocr-onnxruntime", "faster-whisper", "soe-vinorm"):
        deps = {d["name"]: d.get("marker") for d in packages[consumer]["dependencies"]}
        assert deps["onnxruntime"] == "sys_platform != 'win32'", consumer
    frameflow = packages["frameflow"]
    for extra in ("ocr", "asr", "tts-local"):
        deps = {d["name"]: d.get("marker") for d in frameflow["optional-dependencies"][extra]}
        assert deps["onnxruntime-directml"] == "sys_platform == 'win32'", extra


def test_the_gpu_pack_pins_a_cublas_12_release_that_has_a_windows_wheel():
    packages = _lock_packages()
    cublas = packages["nvidia-cublas-cu12"]
    assert cublas["version"].startswith("12.")  # CTranslate2 4.x opens cublas64_12.dll
    assert any(w["url"].endswith("win_amd64.whl") for w in cublas["wheels"])
    deps = packages["frameflow"]["optional-dependencies"]["gpu-cuda"]
    assert [(d["name"], d.get("marker")) for d in deps] == [("nvidia-cublas-cu12", "sys_platform == 'win32'")]
    assert "ctranslate2" in packages and packages["ctranslate2"]["version"].startswith("4.")


def _export(*extras: str) -> str:
    args = ["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--format", "requirements-txt"]
    for extra in extras:
        args += ["--extra", extra]
    return subprocess.run(args, cwd=ROOT, check=True, capture_output=True, text=True).stdout


def _marker_of(text: str, name: str) -> str | None:
    for line in text.splitlines():
        head = line.split("\\")[0].strip()
        if head.startswith(f"{name}=="):
            return head.partition(";")[2].strip() or None
    raise AssertionError(f"{name} is not in the exported lock")


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
@pytest.mark.parametrize("extra", ["ocr", "asr", "tts-local"])
def test_exported_lazy_locks_install_directml_on_windows_and_plain_onnxruntime_elsewhere(extra):
    text = _export(extra)
    # pip evaluates the markers on the target: Windows installs only the DirectML build.
    assert _marker_of(text, "onnxruntime-directml") == "sys_platform == 'win32'"
    assert _marker_of(text, "onnxruntime") == "sys_platform != 'win32'"


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_exported_gpu_pack_lock_holds_only_the_cublas_wheel():
    pack = subtract_requirements(_export("gpu-cuda"), _export())
    assert requirement_names(pack) == ["nvidia-cublas-cu12==12.9.1.4"]
    assert _marker_of(pack, "nvidia-cublas-cu12") == "sys_platform == 'win32'"


def test_only_the_windows_build_ships_the_gpu_pack_lock():
    config = load_build_config(ROOT / "packaging/build-config.toml")
    assert config.targets[WINDOWS].on_demand_extras == ("gpu-cuda",)
    assert config.targets[MAC].on_demand_extras == ()
    assert "gpu-cuda" not in config.lazy_extras  # never installed on first launch


@pytest.mark.parametrize(
    "toml,match",
    [
        ('on_demand_extras = ["gpu"]', "Unknown on_demand_extras"),
        ('on_demand_extras = ["ocr"]', "cannot also be bundled or lazy"),
        ('on_demand_extras = "gpu-cuda"', "must be a list"),
    ],
)
def test_on_demand_extras_are_validated(tmp_path, toml, match):
    path = tmp_path / "c.toml"
    path.write_text(
        '[runtime]\nmechanism="pbs-uv"\ndecision_ref="Packaging mechanism: pbs-uv"\nextras=[]\nlazy_extras=["ocr"]\n'
        f"[targets.{WINDOWS}]\n{toml}\n"
    )
    with pytest.raises(ValueError, match=match):
        load_build_config(path)


def test_subtract_requirements_keeps_only_the_extras_own_packages():
    full = "# header\nfastapi==1.0" + HASH + "    # via frameflow\nnvidia-cublas-cu12==12.9.1.4 ; sys_platform == 'win32'" + HASH + "    # via frameflow\n"
    base = "fastapi==1.0" + HASH
    left = subtract_requirements(full, base)
    assert requirement_names(left) == ["nvidia-cublas-cu12==12.9.1.4"]
    assert "fastapi" not in left and left.startswith("# header\n") and "--hash=sha256:" in left


def test_build_pipeline_ships_the_on_demand_lock_for_its_target(tmp_path, monkeypatch):
    import zipfile
    from types import SimpleNamespace

    import build_runtime as module

    repo = tmp_path / "repo"
    resources = repo / "resources"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs/phase-1-feasibility-results.md").write_text("Packaging mechanism: pbs-uv\n")
    (repo / "pyproject.toml").write_text('[project]\nversion="0.1.0"\n')
    (repo / "engine/frameflow/db/migrations").mkdir(parents=True)
    (resources / "ffmpeg").mkdir(parents=True)
    (resources / "ffmpeg/ffmpeg").write_text("fake ffmpeg")
    monkeypatch.setattr(module, "host_target", lambda: MAC)
    pins = [SimpleNamespace(name=n, version="1", license="t", source_url="https://e") for n in ("ffmpeg", "yt-dlp", "python-runtime")]
    monkeypatch.setattr(module, "load_pins", lambda *a, **kw: pins)

    def stage(artifact, *, cache_dir, resources_dir):
        python = resources_dir / "runtime/python/bin/python3"
        python.parent.mkdir(parents=True)
        python.write_text("fake python")
        (resources_dir / "runtime/python/lib/python3.12").mkdir(parents=True)

    monkeypatch.setattr(module, "stage_artifact", stage)
    monkeypatch.setattr(module, "collect_package_notices", lambda python: [])
    monkeypatch.setattr(module, "adhoc_sign_unsigned_macho", lambda root: [])
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout="ffmpeg version 1\n"))

    def run(args, repo_root, *, env=None):
        if args[:2] == ["uv", "export"]:
            text = "fastapi==1" + HASH
            if "gpu-cuda" in args:
                text += "nvidia-cublas-cu12==12.9.1.4 ; sys_platform == 'win32'" + HASH
            Path(args[args.index("-o") + 1]).write_text(text)
        elif args[:2] == ["uv", "build"]:
            dist = Path(args[args.index("--out-dir") + 1])
            dist.mkdir()
            with zipfile.ZipFile(dist / "frameflow-0.1.0-py3-none-any.whl", "w") as archive:
                for name in ("frameflow/media/render/fonts/NotoSans-Regular.ttf", "frameflow/media/render/fonts/OFL.txt"):
                    archive.writestr(name, b"x")

    monkeypatch.setattr(module, "_run", run)
    config = BuildConfig("pbs-uv", "Packaging mechanism: pbs-uv", (), {MAC: TargetConfig((), ("gpu-cuda",)), WINDOWS: TargetConfig()})
    module.build_runtime(config, MAC, repo_root=repo, resources_dir=resources, build_dir=repo / "build")
    lock = resources / "runtime/on-demand/gpu-cuda.lock.txt"
    assert requirement_names(lock.read_text()) == ["nvidia-cublas-cu12==12.9.1.4"]
    # The first-launch installer only reads runtime/optional: the pack is never installed unasked.
    assert not (resources / "runtime/optional").exists()
