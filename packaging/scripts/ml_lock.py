"""Hash-pinned ML lock for minimal builds: the ML libraries the app installs on first launch.

The lock is the full (base + ML extras) export minus what the base export installs on the
target. A package shared by both sets must have the same version and hashes, otherwise the
bundled base and the downloaded ML set would disagree at runtime. Markers are compared by
what they install on the target: a full-set marker may be broader than the base one.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass

ML_EXTRAS = ("ocr", "asr", "separation", "tts-local")
ML_IMPORTS = (
    "rapidocr_onnxruntime",
    "onnxruntime",
    "faster_whisper",
    "ctranslate2",
    "torch",
    "torchaudio",
    "f5_tts",
)
# Wheels are zip-compressed; an installed tree is roughly three times the download.
INSTALLED_PER_DOWNLOAD = 3
ML_MANIFEST_SCHEMA_VERSION = 1

_MARKER_ENV = {
    "aarch64-apple-darwin": {
        "sys_platform": "darwin",
        "platform_system": "Darwin",
        "platform_machine": "arm64",
        "os_name": "posix",
    },
    "x86_64-pc-windows-msvc": {
        "sys_platform": "win32",
        "platform_system": "Windows",
        "platform_machine": "AMD64",
        "os_name": "nt",
    },
}
_CUDA_PREFIXES = ("nvidia-", "cuda-", "triton")


class LockSplitError(ValueError):
    pass


@dataclass(frozen=True)
class Requirement:
    name: str
    version: str
    marker: str
    hashes: frozenset[str]
    line: str


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_requirements(text: str) -> dict[str, Requirement]:
    """Parse a `uv export --format requirements-txt` file, one entry per requirement."""
    entries: dict[str, Requirement] = {}
    joined = re.sub(r"\\\r?\n", " ", text)
    for raw in joined.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        spec = re.split(r"\s+--hash=", line)[0].strip()
        hashes = frozenset(re.findall(r"--hash=sha256:([0-9a-f]{64})", line))
        requirement, _, marker = spec.partition(";")
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==(\S+)", requirement.strip())
        if match is None:
            raise LockSplitError(f"Requirement is not pinned with ==: {spec}")
        name = _normalise(match.group(1))
        if name in entries:
            raise LockSplitError(f"Requirement listed twice: {name}")
        entries[name] = Requirement(name, match.group(2), marker.strip(), hashes, line)
    return entries


def _format(req: Requirement) -> str:
    spec = f"{req.name}=={req.version}" + (f" ; {req.marker}" if req.marker else "")
    return " \\\n".join([spec, *(f"    --hash=sha256:{h}" for h in sorted(req.hashes))]) + "\n"


def _marker_applies(marker: str, target: str) -> bool:
    if not marker:
        return True
    from packaging.markers import Marker  # build-time only; present in the dev environment

    return Marker(marker).evaluate(dict(_MARKER_ENV[target]))


def split_ml_requirements(
    base_text: str, full_text: str, *, exclude: Collection[str], target: str
) -> str:
    if target not in _MARKER_ENV:
        raise LockSplitError(f"Unsupported target {target}")
    base, full = parse_requirements(base_text), parse_requirements(full_text)
    for name, req in base.items():
        other = full.get(name)
        if other is None or (other.version, other.hashes) != (req.version, req.hashes):
            raise LockSplitError(f"Base requirement differs in the full resolution: {name}")
    excluded = {_normalise(n) for n in exclude}
    lines: list[str] = []
    for name, req in full.items():
        if name in excluded:
            continue
        in_base = name in base and _marker_applies(base[name].marker, target)
        if in_base:
            continue
        if name in base and not _marker_applies(req.marker, target):
            continue  # neither set installs it on this target
        if not req.hashes:
            raise LockSplitError(f"Unhashed requirement: {name}")
        if name.startswith(_CUDA_PREFIXES) and _marker_applies(req.marker, target):
            raise LockSplitError(f"CUDA package would install on {target}: {name}")
        lines.append(_format(req))
    return "".join(lines)


def _wheel_fits(filename: str, target: str) -> bool:
    """Coarse wheel-tag check for CPython 3.12 on the two release targets."""
    parts = filename.removesuffix(".whl").split("-")
    if len(parts) < 5:
        return False
    python_tags, abi_tags, platform_tags = (set(p.split(".")) for p in parts[-3:])
    python_ok = "cp312" in python_tags or any(
        t in ("py3", "py312") for t in python_tags
    ) or ("abi3" in abi_tags and any(t.startswith("cp3") for t in python_tags))
    if target == "aarch64-apple-darwin":
        platform_ok = any(
            p == "any" or (p.startswith("macosx") and p.endswith(("arm64", "universal2")))
            for p in platform_tags
        )
    else:
        platform_ok = any(p in ("any", "win_amd64") for p in platform_tags)
    return python_ok and platform_ok


def wheel_sizes(uv_lock_text: str, target: str) -> dict[str, int]:
    """sha256 -> size for every uv.lock wheel installable on the target."""
    data = tomllib.loads(uv_lock_text)
    sizes: dict[str, int] = {}
    for package in data.get("package", []):
        for wheel in package.get("wheels", []):
            digest = str(wheel.get("hash", "")).removeprefix("sha256:")
            filename = str(wheel.get("url", "")).rsplit("/", 1)[-1]
            if digest and isinstance(wheel.get("size"), int) and _wheel_fits(filename, target):
                sizes[digest] = wheel["size"]
    return sizes


def download_estimate(lock_text: str, sizes: Mapping[str, int]) -> int:
    """For each requirement, the largest target-compatible wheel among its pinned hashes."""
    return sum(
        max((sizes.get(h, 0) for h in req.hashes), default=0)
        for req in parse_requirements(lock_text).values()
    )


def sdist_for(uv_lock_text: str, name: str, version: str) -> tuple[str, str]:
    """(url, sha256) of a package's source distribution as recorded in uv.lock."""
    wanted = _normalise(name)
    for package in tomllib.loads(uv_lock_text).get("package", []):
        if _normalise(str(package.get("name", ""))) == wanted and package.get("version") == version:
            sdist = package.get("sdist") or {}
            digest = str(sdist.get("hash", "")).removeprefix("sha256:")
            if sdist.get("url") and re.fullmatch(r"[0-9a-f]{64}", digest):
                return str(sdist["url"]), digest
    raise LockSplitError(f"No hashed sdist in uv.lock for {wanted}=={version}")


def lock_id(lock_text: str, wheels: Mapping[str, str]) -> str:
    payload = lock_text.encode() + b"\0" + json.dumps(sorted(wheels.items())).encode()
    return hashlib.sha256(payload).hexdigest()


def ml_manifest(
    *, target: str, lock_text: str, wheels: Mapping[str, str], download_bytes: int
) -> dict[str, object]:
    return {
        "schema_version": ML_MANIFEST_SCHEMA_VERSION,
        "target": target,
        "python_abi": "cp312",
        "lock_id": lock_id(lock_text, wheels),
        "lock_file": "requirements.lock.txt",
        "wheels": dict(wheels),
        "imports": list(ML_IMPORTS),
        "download_bytes": download_bytes,
        "installed_bytes": download_bytes * INSTALLED_PER_DOWNLOAD,
    }
