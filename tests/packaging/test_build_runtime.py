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
    for mechanism, target, argv0 in (("pyinstaller", "x86_64-pc-windows-msvc", "runtime/sidecar/frameflow-sidecar.exe"), ("pbs-uv", "aarch64-apple-darwin", "runtime/python/bin/python3"), ("pbs-uv", "x86_64-pc-windows-msvc", "runtime/python/python.exe")):
        manifest = runtime_manifest(cfg(mechanism), target, "0.1.0")
        assert manifest["sidecar_argv"][0] == argv0 and manifest["bundled_tools_dir"] == "tools"


def test_runtime_manifest_pbs_utf8_and_cross_target(monkeypatch):
    assert runtime_manifest(cfg("pbs-uv"), "x86_64-pc-windows-msvc", "0.1.0")["sidecar_argv"][1:5] == ["-I", "-X", "utf8", "-m"]
    monkeypatch.setattr("build_runtime.host_target", lambda: "aarch64-apple-darwin")
    from build_runtime import build_runtime
    with pytest.raises(CrossTargetRefused):
        build_runtime(cfg("pbs-uv"), "x86_64-pc-windows-msvc", repo_root=Path("."), resources_dir=Path("r"), build_dir=Path("b"))
