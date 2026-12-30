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

from notices import BinaryNotice, collect_package_notices, render_notices
from pins import TARGETS, load_pins, stage_artifact

Mechanism = Literal["pyinstaller", "pbs-uv"]
RUNTIME_MANIFEST_SCHEMA_VERSION = 1
ALLOWED_EXTRAS = {"ocr", "asr", "separation", "providers", "tts-local", "gpu-cuda"}
# Hashed locks the app installs only when the user asks (never on first launch), per target.
ON_DEMAND_DIR = "runtime/on-demand"
VIENEU_LOCK_NAME = "vieneu.lock.txt"
# One hashed lock per target (wheels and versions differ); shipped as VIENEU_LOCK_NAME.
VIENEU_SOURCE_LOCKS = {
    "aarch64-apple-darwin": "vieneu.lock.txt",
    "x86_64-pc-windows-msvc": "vieneu-windows.lock.txt",
}
SOURCE_BUILD_PACKAGES = {"antlr4-python3-runtime": "4.9.3", "encodec": "0.1.1"}
SOURCE_BUILD_CONSTRAINTS = "setuptools==84.2.1 --hash=sha256:ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2\n"


class BuildConfigUndecided(ValueError):
    pass


class CrossTargetRefused(ValueError):
    pass


@dataclass(frozen=True)
class TargetConfig:
    uv_extra_args: tuple[str, ...] = ()
    on_demand_extras: tuple[str, ...] = ()


@dataclass(frozen=True)
class BuildConfig:
    mechanism: Mechanism
    decision_ref: str
    extras: tuple[str, ...]
    targets: Mapping[str, TargetConfig]
    lazy_extras: tuple[str, ...] = ()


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
    lazy_extras = runtime.get("lazy_extras", [])
    if not isinstance(lazy_extras, list) or any(not isinstance(extra, str) for extra in lazy_extras):
        raise ValueError("lazy_extras must be a list of strings")
    if set(lazy_extras) - ALLOWED_EXTRAS:
        raise ValueError(f"Unknown lazy_extras: {sorted(set(lazy_extras) - ALLOWED_EXTRAS)}")
    if set(extras) & set(lazy_extras):
        raise ValueError("An extra cannot be both bundled and lazy")
    targets = {}
    for target in TARGETS:
        section = raw.get("targets", {}).get(target, {})
        args = section.get("uv_extra_args", [])
        if not isinstance(args, list) or any(not isinstance(arg, str) for arg in args):
            raise ValueError(f"Invalid uv_extra_args for {target}")
        on_demand = section.get("on_demand_extras", [])
        if not isinstance(on_demand, list) or any(not isinstance(extra, str) for extra in on_demand):
            raise ValueError(f"on_demand_extras for {target} must be a list of strings")
        if set(on_demand) - ALLOWED_EXTRAS:
            raise ValueError(f"Unknown on_demand_extras for {target}: {sorted(set(on_demand) - ALLOWED_EXTRAS)}")
        if set(on_demand) & (set(extras) | set(lazy_extras)):
            raise ValueError("An on-demand extra cannot also be bundled or lazy")
        targets[target] = TargetConfig(tuple(args), tuple(on_demand))
    return BuildConfig(cast(Mechanism, mechanism), decision.strip(), tuple(extras), targets, tuple(lazy_extras))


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


def _requirement_blocks(requirements_text: str) -> list[tuple[str | None, str]]:
    """(``name==version`` or None for comments/options, text) per requirement and its hash lines."""
    blocks: list[tuple[str | None, str]] = []
    for raw in requirements_text.splitlines(keepends=True):
        stripped = raw.strip()
        # Hash continuations and the indented "# via" notes belong to the requirement above.
        if blocks and blocks[-1][0] is not None and (
            blocks[-1][1].rstrip().endswith("\\") or (raw[:1].isspace() and stripped)
        ):
            blocks[-1] = (blocks[-1][0], blocks[-1][1] + raw)
            continue
        match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([^\s;\\]+)", stripped)
        if match and not raw[:1].isspace():
            name = re.sub(r"[-_.]+", "-", match.group(1)).lower()
            blocks.append((f"{name}=={match.group(2)}", raw))
        else:
            blocks.append((None, raw))
    return blocks


def requirement_names(requirements_text: str) -> list[str]:
    return [key for key, _ in _requirement_blocks(requirements_text) if key is not None]


def subtract_requirements(requirements_text: str, base_text: str) -> str:
    """``requirements_text`` without the requirements (same name and version) of ``base_text``."""
    base = set(requirement_names(base_text))
    return "".join(text for key, text in _requirement_blocks(requirements_text) if key not in base)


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
    # Every weight of the subtitle font in the tree: libass picks the face a style's weight needs.
    expected |= {
        p.relative_to(repo_root / "engine").as_posix()
        for p in (package / "media/render/fonts").glob("*.ttf")
    }
    with zipfile.ZipFile(wheel) as archive:
        missing = expected - set(archive.namelist())
        if missing:
            raise ValueError(f"Wheel missing package resources: {sorted(missing)}")


# Parts of the standalone Python that FrameFlow never uses: the desktop toolkit (Tk) and its programs, the C headers,
# pip's own installer and extra copies of the interpreter. Relative to runtime/python; stdlib entries to its library folder.
UNUSED_PYTHON = {
    "posix": (
        "bin/python", "bin/python3.12", "bin/2to3*", "bin/idle3*", "bin/pydoc3*", "bin/python3*-config",
        "include", "share", "lib/pkgconfig", "lib/libtcl*", "lib/libtk*", "lib/tcl*", "lib/tk*", "lib/itcl*", "lib/thread*",
    ),
    "windows": ("include", "libs", "tcl", "DLLs/_tkinter.pyd", "DLLs/tcl*.dll", "DLLs/tk*.dll"),
}
UNUSED_STDLIB = (
    "ensurepip", "idlelib", "lib2to3", "test", "tkinter", "turtle.py", "turtledemo", "config-3.12-*", "lib-dynload/_tkinter*",
)


# Longest path below the resources folder: with the install folder in front it must stay under Windows' 260 characters.
WINDOWS_MAX_REL_PATH = 160


def prune_python(python_root: Path, *, windows: bool) -> int:
    """Remove UNUSED_PYTHON and UNUSED_STDLIB; the bytes freed. pip stays: first launch installs the optional engines with it."""
    stdlib = python_root / ("Lib" if windows else "lib/python3.12")
    if not stdlib.is_dir():
        raise ValueError(f"No Python library folder in {python_root}")
    if not windows and (interpreter := python_root / "bin/python3").is_symlink():
        # The app bundler turns every link into a full copy, so keep one real file under the name the app launches.
        real = interpreter.resolve(strict=True)
        interpreter.unlink()
        os.replace(real, interpreter)
    freed = 0
    for root, patterns in (
        (python_root, UNUSED_PYTHON["windows" if windows else "posix"]),
        (stdlib, UNUSED_STDLIB),
    ):
        for path in [p for pattern in patterns for p in root.glob(pattern)]:
            if path.is_dir() and not path.is_symlink():
                freed += sum(p.lstat().st_size for p in path.rglob("*") if not p.is_dir())
                shutil.rmtree(path)
            elif path.is_symlink() or path.is_file():
                freed += path.lstat().st_size
                path.unlink()
    return freed


def compile_python(python: Path, python_root: Path, *, windows: bool) -> None:
    """Ship the bytecode of the standard library and every package.

    The app runs Python with ``-B`` in a folder it must not write to, so without shipped bytecode each launch compiles
    everything it imports again. ``unchecked-hash``: an installer or a zip may change the files' times, which would make
    ordinary bytecode count as out of date.
    """
    stdlib = python_root / ("Lib" if windows else "lib/python3.12")
    _run(
        [str(python), "-I", "-m", "compileall", "-q", "-f", "-j", "0", "--invalidation-mode", "unchecked-hash",
         # pip runs once, at first launch.
         "-x", r"site-packages[/\\]pip[/\\]", str(stdlib)],
        python_root,
    )
    if windows:  # a few deeply nested SDK modules; Python compiles those in memory when they are imported
        for cached in stdlib.rglob("*.pyc"):
            if len(f"runtime/python/{cached.relative_to(python_root).as_posix()}") > WINDOWS_MAX_REL_PATH:
                cached.unlink()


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
        names=("ffmpeg", "yt-dlp", "python-runtime")
        if config.mechanism == "pbs-uv"
        else ("ffmpeg", "yt-dlp"),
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
    if config.lazy_extras:
        optional_dir = runtime / "optional"
        optional_dir.mkdir(parents=True, exist_ok=True)
        for extra in config.lazy_extras:
            lazy_lock = optional_dir / f"{extra}.lock.txt"
            _run(
                ["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--extra", extra,
                 "--format", "requirements-txt", "-o", str(lazy_lock)], repo_root
            )
            bad_lazy = check_requirements_hashed(lazy_lock.read_text(encoding="utf-8"))
            if bad_lazy:
                raise ValueError(f"Unhashed lazy runtime requirements for {extra}: {bad_lazy}")
            if extra == "tts-local":
                # These two small pure-Python dependencies have no wheels on PyPI.
                # Build/install them in CI rather than passing their sdists to the
                # first-launch installer's --only-binary policy (which fails the
                # entire shared OCR/ASR/voice install).
                lazy_wheels, lazy_sources = split_source_build_requirements(
                    lazy_lock.read_text(encoding="utf-8")
                )
                lazy_lock.write_text(lazy_wheels, encoding="utf-8")
                if lazy_sources.strip():
                    source_requirements = build_dir / "requirements.source-build.lock.txt"
                    source_requirements.write_text(lazy_sources, encoding="utf-8")
    if config.mechanism == "pbs-uv":
        for extra in config.targets[target].on_demand_extras:
            # Shipped as a lock only; the app installs it when the user asks (e.g. the Windows
            # NVIDIA GPU pack), into its own folder, never on first launch.
            on_demand_dir = resources_dir / ON_DEMAND_DIR
            on_demand_dir.mkdir(parents=True, exist_ok=True)
            on_demand_lock = on_demand_dir / f"{extra}.lock.txt"
            full_lock = build_dir / f"on-demand-{extra}.full.lock.txt"
            base_lock = build_dir / "on-demand-base.lock.txt"
            export = ["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--format", "requirements-txt"]
            _run([*export, "--extra", extra, "-o", str(full_lock)], repo_root)
            _run([*export, "-o", str(base_lock)], repo_root)
            # Only the extra's own packages: the runtime Python already has the engine's.
            on_demand_text = subtract_requirements(
                full_lock.read_text(encoding="utf-8"), base_lock.read_text(encoding="utf-8")
            )
            bad_on_demand = check_requirements_hashed(on_demand_text)
            if bad_on_demand or not requirement_names(on_demand_text):
                raise ValueError(f"Unhashed or empty on-demand requirements for {extra}: {bad_on_demand}")
            on_demand_lock.write_text(on_demand_text, encoding="utf-8")
    if config.mechanism == "pbs-uv" and target in VIENEU_SOURCE_LOCKS and "tts-local" in config.lazy_extras:
        # VieNeu-TTS runs in its own package folder (never runtime-packages/runtime/optional):
        # ship only its hashed lock; the app installs it when the user installs VieNeu from Models.
        source_lock = repo_root / "packaging/isolated" / VIENEU_SOURCE_LOCKS[target]
        if not source_lock.is_file():
            raise ValueError(f"Missing VieNeu lock: {source_lock}")
        bad_isolated = check_requirements_hashed(source_lock.read_text(encoding="utf-8"))
        if bad_isolated:
            raise ValueError(f"Unhashed VieNeu requirements: {bad_isolated}")
        isolated_dir = runtime / "isolated"
        isolated_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_lock, isolated_dir / VIENEU_LOCK_NAME)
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
        install.append("--no-cache")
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
            str(wheels[0]),
        ],
        repo_root,
    )
    packages = collect_package_notices(python)
    if config.mechanism == "pbs-uv":
        python_root = runtime / "python"
        print(f"Removed {prune_python(python_root, windows=windows) / 1e6:.1f} MB of unused Python files")
        compile_python(python, python_root, windows=windows)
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
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    try:
        config = load_build_config(repo / "packaging/build-config.toml")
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
