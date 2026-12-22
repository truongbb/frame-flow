"""Static bundle checks and optional sidecar smoke launch."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import queue
import secrets
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

from build_runtime import (
    RUNTIME_MANIFEST_SCHEMA_VERSION,
    BuildConfig,
    check_requirements_hashed,
    runtime_manifest,
)
from ml_lock import ML_MANIFEST_SCHEMA_VERSION, lock_id
from pins import TARGETS, PinsInvalid, load_pins

WINDOWS_MAX_REL_PATH = 160
FORBIDDEN_GLOBS = ("*.db", "*.db-wal", "*cookies*", ".env", ".env.*", "*.sqlite")
# Python source/bytecode named like a credential (the standard library's http/cookies.py,
# vendored requests/cookies.py) ships in every python-build-standalone runtime; the
# cookie rule targets credential files such as cookies.txt or *.cookies.enc.
CODE_SUFFIXES = (".py", ".pyc", ".pyi")


def _forbidden(name: str, rel: str) -> bool:
    for pattern in FORBIDDEN_GLOBS:
        if pattern == "*cookies*" and name.endswith(CODE_SUFFIXES):
            continue
        if fnmatch(name, pattern) or fnmatch(rel, pattern):
            return True
    return False


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _checked_manifest(resources: Path, target: str) -> dict:
    manifest = json.loads((resources / "runtime/manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schema_version") != RUNTIME_MANIFEST_SCHEMA_VERSION:
        raise ValueError("unsupported runtime manifest schema_version")
    if manifest.get("target") != target:
        raise ValueError("runtime manifest target mismatch")
    mechanism = manifest.get("mechanism")
    if mechanism not in {"pyinstaller", "pbs-uv"} or not isinstance(manifest.get("app_version"), str):
        raise ValueError("invalid runtime manifest mechanism/app_version")
    expected = runtime_manifest(BuildConfig(mechanism, "", (), {}), target, manifest["app_version"])
    if manifest != expected:
        raise ValueError("runtime manifest argv, directories or env violate the schema contract")
    executable = (resources / manifest["sidecar_argv"][0]).resolve()
    if not executable.is_relative_to(resources.resolve()):
        raise ValueError("runtime manifest executable escapes resources")
    return manifest


def _verify_ml_bundle(resources: Path, target: str) -> list[str]:
    """runtime/ml/ is optional (full builds bundle the libraries); when present it must agree."""
    ml = resources / "runtime/ml"
    manifest_path = ml / "manifest.json"
    if not manifest_path.exists():
        return []
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        lock_text = (ml / manifest["lock_file"]).read_text(encoding="utf-8")
        wheels = dict(manifest["wheels"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [f"runtime/ml/manifest.json: {exc}"]
    problems: list[str] = []
    if manifest.get("schema_version") != ML_MANIFEST_SCHEMA_VERSION:
        problems.append("runtime/ml/manifest.json: unsupported schema_version")
    if manifest.get("target") != target:
        problems.append("runtime/ml/manifest.json: target mismatch")
    problems.extend(f"runtime/ml/{manifest['lock_file']}: unhashed {r}" for r in check_requirements_hashed(lock_text))
    for name, digest in wheels.items():
        wheel = ml / "wheels" / name
        if not wheel.is_file():
            problems.append(f"runtime/ml/wheels/{name}: missing")
        elif _sha(wheel) != digest:
            problems.append(f"runtime/ml/wheels/{name}: sha256 mismatch")
    if manifest.get("lock_id") != lock_id(lock_text, wheels):
        problems.append("runtime/ml/manifest.json: lock_id does not match the lock and wheels")
    return problems


def verify_resources(resources: Path, target: str, pins_dir: Path) -> list[str]:
    problems: list[str] = []
    try:
        manifest = _checked_manifest(resources, target)
    except (OSError, ValueError) as exc:
        return [f"runtime/manifest.json: {exc}"]
    if manifest.get("schema_version") != RUNTIME_MANIFEST_SCHEMA_VERSION:
        problems.append("runtime/manifest.json: unsupported schema_version")
    if manifest.get("target") != target:
        problems.append(f"runtime/manifest.json: target mismatch ({manifest.get('target')!r})")
    try:
        argv = manifest["sidecar_argv"]
        if not isinstance(argv, list) or not argv or not isinstance(argv[0], str):
            raise ValueError("sidecar_argv is invalid")
        sidecar = resources / argv[0]
        if not sidecar.is_file():
            problems.append(f"sidecar executable missing: {argv[0]}")
        elif not target.startswith("x86_64-pc-windows") and not os.access(sidecar, os.X_OK):
            problems.append(f"sidecar executable is not executable: {argv[0]}")
    except (KeyError, TypeError, ValueError) as exc:
        problems.append(f"runtime/manifest.json: {exc}")
    try:
        mechanism = manifest.get("mechanism")
        names = ("ffmpeg", "yt-dlp", "uv", "python-runtime") if mechanism == "pbs-uv" else ("ffmpeg", "yt-dlp", "uv")
        pins = load_pins(pins_dir, target, names=names)
    except (PinsInvalid, OSError, ValueError) as exc:
        return [*problems, f"pins: {exc}"]
    for artifact in pins:
        for item in artifact.files:
            path = resources / item.dest
            if not path.is_file():
                problems.append(f"{item.dest}: missing")
            elif _sha(path) != item.sha256:
                problems.append(f"{item.dest}: sha256 mismatch")
    for name in ("ffmpeg", "yt-dlp"):
        group = [a for a in pins if a.name == name]
        if not group:
            continue
        record_path = resources / ("ffmpeg/PINS.json" if name == "ffmpeg" else "tools/yt-dlp.json")
        try:
            record = json.loads(record_path.read_text())
            expected: dict[str, object] = {"version": group[0].version}
            if name == "ffmpeg":
                expected.update({Path(item.dest).stem: {"sha256": item.sha256} for a in group for item in a.files})
            else:
                expected["sha256"] = group[0].files[0].sha256
            if record != expected:
                problems.append(f"{record_path.relative_to(resources)}: metadata disagrees with pins")
        except (OSError, ValueError):
            problems.append(f"{record_path.relative_to(resources)}: missing or invalid")
    problems.extend(_verify_ml_bundle(resources, target))
    notices = resources / "THIRD_PARTY_NOTICES.txt"
    if not notices.is_file():
        problems.append("THIRD_PARTY_NOTICES.txt: missing")
    else:
        content = notices.read_text(encoding="utf-8", errors="replace")
        for required in ("FFmpeg", "yt-dlp", "Python", "configuration:"):
            if required not in content:
                problems.append(f"THIRD_PARTY_NOTICES.txt: missing {required}")
    for path in resources.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(resources).as_posix()
        if _forbidden(path.name, rel):
            problems.append(f"forbidden file: {rel}")
        if target.startswith("x86_64-pc-windows") and len(rel) > WINDOWS_MAX_REL_PATH:
            problems.append(f"relative path exceeds {WINDOWS_MAX_REL_PATH}: {rel}")
    return problems


def scrubbed_env(base: Mapping[str, str], *, target: str, resources: Path, app_data: Path, models_dir: Path, token: str) -> dict[str, str]:
    keep = {key: value for key, value in base.items() if key in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "HOME", "LANG", "LOCALAPPDATA", "APPDATA"}}
    system_root = base.get("SYSTEMROOT", base.get("WINDIR", r"C:\Windows"))
    keep["PATH"] = f"{system_root}\\System32;{system_root}" if target.startswith("x86_64") else "/usr/bin:/bin:/usr/sbin:/sbin"
    keep.update({"FRAMEFLOW_APP_DATA": str(app_data), "FRAMEFLOW_MODELS_DIR": str(models_dir), "FRAMEFLOW_FFMPEG_DIR": str(resources / "ffmpeg"), "FRAMEFLOW_BUNDLED_TOOLS_DIR": str(resources / "tools"), "FRAMEFLOW_API_TOKEN": token})
    manifest = resources / "runtime/manifest.json"
    if manifest.is_file():
        keep["FRAMEFLOW_RUNTIME_MECHANISM"] = json.loads(manifest.read_text())["mechanism"]
    return keep


@dataclass(frozen=True)
class SmokeResult:
    ready: dict[str, object]
    health: dict[str, object]
    exit_code: int
    problems: list[str]


def smoke_launch(resources: Path, target: str, *, timeout_s: float = 60.0) -> SmokeResult:
    manifest = _checked_manifest(resources, target)
    with tempfile.TemporaryDirectory(prefix="frameflow-smoke-") as temp:
        root = Path(temp)
        app_data, models = root / "Dự án thử-app", root / "Dự án thử-models"
        app_data.mkdir(); models.mkdir()
        token = secrets.token_urlsafe(32)
        env = scrubbed_env(os.environ, target=target, resources=resources, app_data=app_data, models_dir=models, token=token)
        process = subprocess.Popen([str(resources / arg) if index == 0 else arg for index, arg in enumerate(manifest["sidecar_argv"])], cwd=resources, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + timeout_s
        ready: dict[str, object] = {}
        health: dict[str, object] = {}
        problems: list[str] = []
        lines: queue.Queue[str] = queue.Queue()
        def reader() -> None:
            if process.stdout:
                for line in process.stdout:
                    lines.put(line)
        def drain_stderr() -> None:
            if process.stderr:
                for _ in process.stderr:
                    pass
        threading.Thread(target=reader, daemon=True).start()
        threading.Thread(target=drain_stderr, daemon=True).start()
        try:
            while time.monotonic() < deadline:
                try:
                    line = lines.get(timeout=min(0.1, max(0.001, deadline - time.monotonic())))
                except queue.Empty:
                    if process.poll() is not None:
                        break
                    continue
                if line.startswith("FRAMEFLOW_READY "):
                    ready = json.loads(line.split(" ", 1)[1])
                    break
            if not ready:
                problems.append("readiness timeout waiting for FRAMEFLOW_READY")
            else:
                port = ready.get("port")
                if not isinstance(port, int) or not 1 <= port <= 65535:
                    raise ValueError("Invalid readiness port")
                while time.monotonic() < deadline:
                    request = urllib.request.Request(f"http://127.0.0.1:{port}/health", headers={"Authorization": f"Bearer {token}"})
                    try:
                        with urllib.request.urlopen(request, timeout=min(1, max(0.01, deadline - time.monotonic()))) as response:
                            health = json.load(response)
                    except (urllib.error.URLError, TimeoutError):
                        time.sleep(0.1)
                        continue
                    if health.get("probes_complete") is True:
                        break
                    time.sleep(0.1)
                if health.get("probes_complete") is not True:
                    problems.append(f"probe timeout; last health: {health}")
                else:
                    runtime = health.get("runtime", {})
                    if not isinstance(runtime, dict) or runtime.get("mechanism") != manifest["mechanism"] or runtime.get("utf8_mode") is not True:
                        problems.append("runtime mechanism or utf8_mode mismatch")
                    for key, expected in (("ffmpeg_source", "bundled"), ("ffmpeg_integrity", "verified")):
                        if health.get(key) != expected:
                            problems.append(f"{key}: expected {expected}, got {health.get(key)!r}")
                    if not health.get("ffmpeg_version"):
                        problems.append("ffmpeg_version missing after probes completed")
                    cli = [str(resources / arg) if index == 0 else arg for index, arg in enumerate(manifest["cli_argv"])]
                    doctor = subprocess.run([*cli, "doctor"], cwd=resources, env=env, capture_output=True, text=True, check=False, timeout=max(0.1, deadline - time.monotonic()))
                    if doctor.returncode != 0:
                        problems.append(f"doctor exit code {doctor.returncode}")
                    try:
                        json.loads(doctor.stdout)
                    except ValueError:
                        problems.append("doctor did not print JSON")
            if process.stdin:
                process.stdin.close()
            try:
                code = process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                problems.append("sidecar did not exit within 12 seconds after stdin EOF")
                process.kill()
                code = process.wait(timeout=5)
            if code != 0:
                problems.append(f"sidecar exit code {code}")
            return SmokeResult(ready, health, code, problems)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            problems.append(str(exc))
            return SmokeResult(ready, health, process.poll() if process.poll() is not None else -1, problems)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def verify_macos_signatures(resources: Path) -> list[str]:
    if platform.system() != "Darwin":
        return []
    problems: list[str] = []
    for path in resources.rglob("*"):
        if not path.is_file():
            continue
        with path.open("rb") as stream:
            magic = stream.read(4)
        if magic in {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}:
            result = subprocess.run(["codesign", "--verify", "--strict", str(path)], check=False, capture_output=True, text=True)
            if result.returncode:
                problems.append(f"unsigned Mach-O: {path.relative_to(resources)}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", choices=TARGETS, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--pins", type=Path, required=True)
    parser.add_argument("--no-smoke", action="store_true")
    args = parser.parse_args(argv)
    # The smoke launch runs the sidecar with cwd=resources: argv0 must not stay relative.
    args.resources, args.pins = args.resources.resolve(), args.pins.resolve()
    problems = verify_resources(args.resources, args.target, args.pins)
    problems.extend(verify_macos_signatures(args.resources))
    if not args.no_smoke and not problems:
        smoke = smoke_launch(args.resources, args.target)
        problems.extend(smoke.problems)
        if not problems:
            print(json.dumps({"mechanism": json.loads((args.resources / "runtime/manifest.json").read_text())["mechanism"], "ready": smoke.ready, "health": smoke.health, "exit_code": smoke.exit_code}, indent=2))
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
