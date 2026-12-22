"""Native runtime build pipeline, gated by the recorded Phase-0 mechanism."""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import tomllib
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from ml_lock import (
    ML_EXTRAS,
    download_estimate,
    ml_manifest,
    sdist_for,
    split_ml_requirements,
    wheel_sizes,
)
from notices import BinaryNotice, collect_package_notices, render_notices
from pins import TARGETS, download_verified, load_pins, sha256_file, stage_artifact

Mechanism = Literal["pyinstaller", "pbs-uv"]
RUNTIME_MANIFEST_SCHEMA_VERSION = 1
ALLOWED_EXTRAS = {"ocr", "asr", "separation", "providers", "tts-local"}
SOURCE_BUILD_PACKAGES = {"antlr4-python3-runtime": "4.9.3", "encodec": "0.1.1"}
SOURCE_BUILD_CONSTRAINTS = "setuptools==84.2.1 --hash=sha256:ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2\n"


class BuildConfigUndecided(ValueError):
    pass


class CrossTargetRefused(ValueError):
    pass


@dataclass(frozen=True)
class TargetConfig:
    uv_extra_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class BuildConfig:
    mechanism: Mechanism
    decision_ref: str
    extras: tuple[str, ...]
    targets: Mapping[str, TargetConfig]


def load_build_config(path: Path) -> BuildConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    runtime = raw.get("runtime", {})
    mechanism = runtime.get("mechanism")
    decision = runtime.get("decision_ref", "")
    if mechanism == "undecided" or not isinstance(decision, str) or not decision.strip():
        raise BuildConfigUndecided(
            "Record Packaging mechanism in docs/phase-1-feasibility-results.md and copy the exact line to decision_ref"
        )
    if mechanism not in {"pyinstaller", "pbs-uv"}:
        raise ValueError(f"Unknown mechanism: {mechanism!r}")
    if decision.strip() != f"Packaging mechanism: {mechanism}":
        raise BuildConfigUndecided(
            "decision_ref must be the exact Packaging mechanism line from docs/phase-1-feasibility-results.md"
        )
    extras = runtime.get("extras", [])
    if not isinstance(extras, list) or any(not isinstance(extra, str) for extra in extras):
        raise ValueError("extras must be a list of strings")
    if set(extras) - ALLOWED_EXTRAS:
        raise ValueError(f"Unknown extras: {sorted(set(extras) - ALLOWED_EXTRAS)}")
    targets = {}
    for target in TARGETS:
        args = raw.get("targets", {}).get(target, {}).get("uv_extra_args", [])
        if not isinstance(args, list) or any(not isinstance(arg, str) for arg in args):
            raise ValueError(f"Invalid uv_extra_args for {target}")
        targets[target] = TargetConfig(tuple(args))
    return BuildConfig(cast(Mechanism, mechanism), decision.strip(), tuple(extras), targets)


def host_target() -> str:
    system, machine = platform.system(), platform.machine().lower()
    if system == "Darwin" and machine in {"arm64", "aarch64"}:
        return "aarch64-apple-darwin"
    if system == "Windows" and machine in {"amd64", "x86_64", "x64"}:
        return "x86_64-pc-windows-msvc"
    raise CrossTargetRefused(f"Unsupported build host {system}/{machine}")


def check_requirements_hashed(requirements_text: str) -> list[str]:
    text = re.sub(r"\\\r?\n", " ", requirements_text)
    bad = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(
            ("#", "--index-url ", "--extra-index-url ", "--find-links ")
        ):
            continue
        hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})(?=\s|$)", line)
        requirement = re.split(r"\s+--hash=", line)[0].strip()
        if (
            not hashes
            or "==" not in requirement
            or requirement.startswith(("-", "http:", "https:", "file:"))
        ):
            bad.append(requirement)
    return bad


def split_source_build_requirements(requirements_text: str) -> tuple[str, str]:
    wheel_lines: list[str] = []
    source_lines: list[str] = []
    for raw in re.sub(r"\\\r?\n", " ", requirements_text).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            wheel_lines.append(raw)
            continue
        requirement = re.split(r"\s+--hash=", line)[0].strip()
        match = re.match(r"^([A-Za-z0-9_.-]+)==([^\s]+)$", requirement)
        name = match.group(1).lower() if match else ""
        if name in SOURCE_BUILD_PACKAGES:
            if not match or match.group(2) != SOURCE_BUILD_PACKAGES[name] or not re.search(r"--hash=sha256:[0-9a-f]{64}(?=\s|$)", line):
                raise ValueError(f"Source-build requirement must be pinned and hashed: {line}")
            source_lines.append(raw)
        else:
            wheel_lines.append(raw)
    return "\n".join(wheel_lines).rstrip() + "\n", "\n".join(source_lines).rstrip() + "\n"


def runtime_manifest(config: BuildConfig, target: str, app_version: str) -> dict[str, object]:
    if target not in TARGETS:
        raise CrossTargetRefused(f"Unsupported target {target}")
    windows = target == "x86_64-pc-windows-msvc"
    if config.mechanism == "pyinstaller":
        sidecar = ["runtime/sidecar/frameflow-sidecar" + (".exe" if windows else "")]
        cli = sidecar[:]
    else:
        executable = "runtime/python/python.exe" if windows else "runtime/python/bin/python3"
        sidecar = [executable, "-I", "-B", "-X", "utf8", "-m", "frameflow.sidecar"]
        cli = [*sidecar[:-1], "frameflow"]
    return {
        "schema_version": RUNTIME_MANIFEST_SCHEMA_VERSION,
        "mechanism": config.mechanism,
        "target": target,
        "app_version": app_version,
        "sidecar_argv": sidecar,
        "cli_argv": cli,
        "ffmpeg_dir": "ffmpeg",
        "bundled_tools_dir": "tools",
        "env": {"FRAMEFLOW_RUNTIME_MECHANISM": config.mechanism},
    }


MACHO_MAGICS = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}


def adhoc_sign_unsigned_macho(root: Path, *, run=subprocess.run) -> list[Path]:
    """Ad-hoc sign every Mach-O under root that fails `codesign --verify --strict`.

    Some wheels (e.g. universal .so files) ship without any signature; the bundle
    verifier refuses them and macOS may refuse to load them. Returns the signed files.
    """
    signed: list[Path] = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as f:
            if f.read(4) not in MACHO_MAGICS:
                continue
        if (
            run(
                ["codesign", "--verify", "--strict", str(path)],
                check=False,
                capture_output=True,
                text=True,
            ).returncode
            == 0
        ):
            continue
        run(
            ["codesign", "--force", "--sign", "-", str(path)],
            check=True,
            capture_output=True,
            text=True,
        )
        signed.append(path)
    return signed


def _run(args: list[str], repo_root: Path, *, env: Mapping[str, str] | None = None) -> None:
    subprocess.run(args, cwd=repo_root, env=env, check=True)


def verify_wheel_resources(wheel: Path, repo_root: Path) -> None:
    package = repo_root / "engine/frameflow"
    expected = {
        p.relative_to(repo_root / "engine").as_posix()
        for p in (package / "db/migrations").glob("*.sql")
    }
    expected |= {
        "frameflow/media/render/fonts/NotoSans-Regular.ttf",
        "frameflow/media/render/fonts/OFL.txt",
    }
    with zipfile.ZipFile(wheel) as archive:
        missing = expected - set(archive.namelist())
        if missing:
            raise ValueError(f"Wheel missing package resources: {sorted(missing)}")


def stage_ml_bundle(
    *, repo_root: Path, resources_dir: Path, build_dir: Path, target: str, base_requirements: str
) -> Path:
    """Write resources/runtime/ml/: the hash-pinned ML lock, pre-built sdist wheels, manifest.

    Minimal builds ship without the ML libraries; the app installs this exact set on first
    launch. Source-only packages are built here so the user's machine never compiles.
    """
    build_dir.mkdir(parents=True, exist_ok=True)
    full = build_dir / "requirements.full.lock.txt"
    _run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--no-emit-project",
            *[arg for extra in ML_EXTRAS for arg in ("--extra", extra)],
            "--format",
            "requirements-txt",
            "-o",
            str(full),
        ],
        repo_root,
    )
    lock_text = split_ml_requirements(
        base_requirements,
        full.read_text(encoding="utf-8"),
        exclude=SOURCE_BUILD_PACKAGES,
        target=target,
    )
    ml_dir = resources_dir / "runtime/ml"
    wheels_dir = ml_dir / "wheels"
    shutil.rmtree(ml_dir, ignore_errors=True)
    wheels_dir.mkdir(parents=True)
    uv_lock = (repo_root / "uv.lock").read_text(encoding="utf-8")
    constraints = build_dir / "source-build-constraints.txt"
    constraints.write_text(SOURCE_BUILD_CONSTRAINTS, encoding="utf-8")
    for name, version in SOURCE_BUILD_PACKAGES.items():
        url, digest = sdist_for(uv_lock, name, version)
        sdist = download_verified(url, digest, build_dir / "sdist" / url.rsplit("/", 1)[-1])
        _run(
            [
                "uv",
                "build",
                "--wheel",
                "--build-constraints",
                str(constraints),
                "--out-dir",
                str(wheels_dir),
                str(sdist),
            ],
            repo_root,
        )
    wheels = {p.name: sha256_file(p) for p in sorted(wheels_dir.glob("*.whl"))}
    if len(wheels) != len(SOURCE_BUILD_PACKAGES):
        raise ValueError(f"Expected {len(SOURCE_BUILD_PACKAGES)} pre-built ML wheels, got {sorted(wheels)}")
    (ml_dir / "requirements.lock.txt").write_text(lock_text, encoding="utf-8")
    download = download_estimate(lock_text, wheel_sizes(uv_lock, target)) + sum(
        (wheels_dir / n).stat().st_size for n in wheels
    )
    manifest = ml_dir / "manifest.json"
    manifest.write_text(
        json.dumps(
            ml_manifest(target=target, lock_text=lock_text, wheels=wheels, download_bytes=download),
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return manifest


def build_runtime(
    config: BuildConfig, target: str, *, repo_root: Path, resources_dir: Path, build_dir: Path
) -> Path:
    if target != host_target():
        raise CrossTargetRefused(f"Target {target} does not match build host {host_target()}")
    if config.mechanism not in {"pyinstaller", "pbs-uv"}:
        raise BuildConfigUndecided("Record the Phase-0 packaging mechanism first")
    if config.mechanism == "pyinstaller" and "tts-local" in config.extras:
        raise BuildConfigUndecided("PyInstaller does not support the tts-local extra; use the selected pbs-uv mechanism")
    ledger = (repo_root / "docs/phase-1-feasibility-results.md").read_text(encoding="utf-8")
    if config.decision_ref not in ledger.splitlines():
        raise BuildConfigUndecided(
            "decision_ref is not recorded in docs/phase-1-feasibility-results.md"
        )
    repo_root, resources_dir, build_dir = (
        repo_root.resolve(),
        resources_dir.resolve(),
        build_dir.resolve(),
    )
    if (
        resources_dir == repo_root
        or build_dir == repo_root
        or not resources_dir.is_relative_to(repo_root)
        or not build_dir.is_relative_to(repo_root)
        or resources_dir.is_relative_to(build_dir)
        or build_dir.is_relative_to(resources_dir)
    ):
        raise ValueError(
            "Build and resources directories must be separate descendants of the repository"
        )
    pins = load_pins(
        repo_root / "packaging/pins",
        target,
        names=("ffmpeg", "yt-dlp", "uv", "python-runtime")
        if config.mechanism == "pbs-uv"
        else ("ffmpeg", "yt-dlp", "uv"),
    )
    pyinstaller_reqs = repo_root / "packaging/pyinstaller/requirements-pyinstaller.txt"
    if config.mechanism == "pyinstaller" and check_requirements_hashed(
        pyinstaller_reqs.read_text()
    ):
        raise BuildConfigUndecided(
            "PyInstaller requirements must be hash-pinned from the Phase-0 decision"
        )
    runtime = resources_dir / "runtime"
    shutil.rmtree(runtime, ignore_errors=True)
    runtime.mkdir(parents=True)
    build_dir.mkdir(parents=True, exist_ok=True)
    requirements = build_dir / "requirements.lock.txt"
    _run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--no-emit-project",
            *[arg for extra in config.extras for arg in ("--extra", extra)],
            "--format",
            "requirements-txt",
            "-o",
            str(requirements),
        ],
        repo_root,
    )
    requirements_text = requirements.read_text(encoding="utf-8")
    bad = check_requirements_hashed(requirements_text)
    if bad:
        raise ValueError(f"Unhashed runtime requirements: {bad}")
    wheel_requirements = requirements
    source_requirements: Path | None = None
    if "tts-local" in config.extras:
        wheel_text, source_text = split_source_build_requirements(requirements_text)
        wheel_requirements = build_dir / "requirements.wheel-only.lock.txt"
        source_requirements = build_dir / "requirements.source-build.lock.txt"
        wheel_requirements.write_text(wheel_text, encoding="utf-8")
        source_requirements.write_text(source_text, encoding="utf-8")
    windows = target == "x86_64-pc-windows-msvc"
    if config.mechanism == "pbs-uv":
        stage_artifact(
            next(p for p in pins if p.name == "python-runtime"),
            cache_dir=build_dir / "cache",
            resources_dir=resources_dir,
        )
        python = runtime / ("python/python.exe" if windows else "python/bin/python3")
    else:
        venv = build_dir / "venv"
        _run(["uv", "venv", str(venv), "--python", "3.12"], repo_root)
        python = venv / ("Scripts/python.exe" if windows else "bin/python")
    install = [
        "uv",
        "pip",
        "install",
        "--python",
        str(python),
        "--require-hashes",
        "--no-deps",
        "--only-binary",
        ":all:",
        "-r",
        str(wheel_requirements),
    ]
    if config.mechanism == "pbs-uv":
        install.extend(("--compile-bytecode", "--no-cache"))
    else:
        install.extend(("-r", str(pyinstaller_reqs)))
    install.extend(config.targets[target].uv_extra_args)
    _run(install, repo_root)
    if source_requirements is not None:
        constraints = build_dir / "source-build-constraints.txt"
        constraints.write_text(SOURCE_BUILD_CONSTRAINTS, encoding="utf-8")
        source_install = ["uv", "pip", "install", "--python", str(python), "--require-hashes", "--no-deps", "--no-binary", ",".join(SOURCE_BUILD_PACKAGES), "--build-constraints", str(constraints), "-r", str(source_requirements)]
        source_install.extend(config.targets[target].uv_extra_args)
        _run(source_install, repo_root)
    dist = build_dir / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    _run(["uv", "build", "--wheel", "--out-dir", str(dist)], repo_root)
    wheels = list(dist.glob("*.whl"))
    if len(wheels) != 1:
        raise ValueError("Expected exactly one newly built FrameFlow wheel")
    verify_wheel_resources(wheels[0], repo_root)
    _run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(python),
            "--no-deps",
            *(["--compile-bytecode"] if config.mechanism == "pbs-uv" else []),
            str(wheels[0]),
        ],
        repo_root,
    )
    if config.mechanism == "pbs-uv" and not set(ML_EXTRAS) <= set(config.extras):
        stage_ml_bundle(
            repo_root=repo_root,
            resources_dir=resources_dir,
            build_dir=build_dir,
            target=target,
            base_requirements=requirements_text,
        )
    packages = collect_package_notices(python)
    if config.mechanism == "pyinstaller":
        env = dict(os.environ, FRAMEFLOW_BUILD_EXTRAS=json.dumps(config.extras))
        _run(
            [
                str(python),
                "-m",
                "PyInstaller",
                str(repo_root / "packaging/pyinstaller/frameflow-sidecar.spec"),
                "--distpath",
                str(runtime),
                "--workpath",
                str(build_dir / "pyi-work"),
                "--noconfirm",
            ],
            repo_root,
            env=env,
        )
    executable = (
        resources_dir
        / cast(list[str], runtime_manifest(config, target, "0.1.0")["sidecar_argv"])[0]
    )
    if not executable.is_file():
        raise ValueError("Runtime build did not produce the manifest executable")
    ffmpeg = resources_dir / "ffmpeg" / ("ffmpeg.exe" if windows else "ffmpeg")
    version = subprocess.run(
        [str(ffmpeg), "-version"], check=True, capture_output=True, text=True
    ).stdout
    binary_notices = [
        BinaryNotice(
            p.name if p.name != "ffmpeg" else "FFmpeg",
            p.version,
            p.license,
            p.source_url,
            version if p.name == "ffmpeg" else "",
        )
        for p in pins
    ]
    binary_notices.append(
        BinaryNotice(
            "Python",
            "3.12",
            "PSF-2.0",
            "https://www.python.org/",
            "Runtime interpreter version is pinned in uv.lock or python-runtime.json",
        )
    )
    (resources_dir / "THIRD_PARTY_NOTICES.txt").write_text(
        render_notices(packages, binary_notices), encoding="utf-8"
    )
    if not windows:
        adhoc_sign_unsigned_macho(resources_dir)
    manifest = runtime / "manifest.json"
    app_version = tomllib.loads((repo_root / "pyproject.toml").read_text())["project"]["version"]
    manifest.write_text(
        json.dumps(runtime_manifest(config, target, app_version), indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, choices=TARGETS)
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "packaging/build-config.toml",
        help="Build profile TOML; the default profile excludes ML backends",
    )
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    try:
        config = load_build_config(args.config.resolve())
        print(
            build_runtime(
                config,
                args.target,
                repo_root=repo,
                resources_dir=repo / "apps/desktop/src-tauri/resources",
                build_dir=repo / "packaging/build" / args.target,
            )
        )
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
