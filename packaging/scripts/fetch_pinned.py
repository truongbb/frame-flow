"""Stage the pinned FFmpeg, yt-dlp (and optionally Python runtime) into Tauri resources.

    python packaging/scripts/fetch_pinned.py --target aarch64-apple-darwin [--with-python]

Refuses a target other than the host, and refuses any pins file that still holds a
placeholder. Writes ``ffmpeg/PINS.json`` (read by the engine's integrity check) and
``tools/yt-dlp.json`` next to the staged binaries.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import BinaryIO

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pins import (
    PinnedArtifact,
    PinsInvalid,
    _urlopen,
    load_pins,
    stage_artifact,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PINS = REPO_ROOT / "packaging" / "pins"
DEFAULT_RESOURCES = REPO_ROOT / "apps" / "desktop" / "src-tauri" / "resources"
DEFAULT_CACHE = REPO_ROOT / "packaging" / "build" / "cache"


class CrossTargetRefused(Exception):
    pass


def host_target() -> str:
    """Inline host check until Task 2's build_runtime.host_target exists."""
    system = platform.system()
    machine = platform.machine().lower()
    if system == "Darwin" and machine in ("arm64", "aarch64"):
        return "aarch64-apple-darwin"
    if system == "Windows" and machine in ("amd64", "x86_64"):
        return "x86_64-pc-windows-msvc"
    return f"unsupported-{system.lower()}-{machine}"


def _tool_name(dest: str) -> str:
    base = dest.rsplit("/", 1)[-1]
    return base[:-4] if base.lower().endswith(".exe") else base


def write_ffmpeg_pins(artifacts: Sequence[PinnedArtifact], resources_dir: Path) -> Path:
    """One record for every FFmpeg download of the target (they share the pin's version)."""
    record: dict[str, object] = {"version": artifacts[0].version}
    for artifact in artifacts:
        for f in artifact.files:
            record[_tool_name(f.dest)] = {"sha256": f.sha256}
    path = resources_dir / "ffmpeg" / "PINS.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def write_ytdlp_record(artifact: PinnedArtifact, resources_dir: Path) -> Path:
    [f] = artifact.files
    path = resources_dir / "tools" / "yt-dlp.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": artifact.version, "sha256": f.sha256}, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    return path


def fetch(
    target: str,
    *,
    with_python: bool = False,
    pins_dir: Path = DEFAULT_PINS,
    resources_dir: Path = DEFAULT_RESOURCES,
    cache_dir: Path = DEFAULT_CACHE,
    opener: Callable[[str], BinaryIO] = _urlopen,
    host: Callable[[], str] = host_target,
) -> list[Path]:
    if target != host():
        raise CrossTargetRefused(
            f"target {target} is not this host ({host()}); build each target on its own OS"
        )
    names: Sequence[str] = (
        ("ffmpeg", "yt-dlp", "uv", "python-runtime")
        if with_python
        else (
            "ffmpeg",
            "yt-dlp",
            "uv",
        )
    )
    # load_pins validates every requested file before anything is downloaded.
    artifacts = load_pins(pins_dir, target, names=names)
    placed: list[Path] = []
    for artifact in artifacts:
        placed += stage_artifact(
            artifact, cache_dir=cache_dir, resources_dir=resources_dir, opener=opener
        )
        if artifact.name == "yt-dlp":
            placed.append(write_ytdlp_record(artifact, resources_dir))
    ffmpeg = [a for a in artifacts if a.name == "ffmpeg"]
    if ffmpeg:
        placed.append(write_ffmpeg_pins(ffmpeg, resources_dir))
    return placed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True)
    parser.add_argument("--with-python", action="store_true")
    parser.add_argument("--pins", type=Path, default=DEFAULT_PINS)
    parser.add_argument("--resources", type=Path, default=DEFAULT_RESOURCES)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    args = parser.parse_args(argv)
    try:
        placed = fetch(
            args.target,
            with_python=args.with_python,
            pins_dir=args.pins,
            resources_dir=args.resources,
            cache_dir=args.cache,
        )
    except (PinsInvalid, CrossTargetRefused) as exc:
        print(f"fetch-pins refused: {exc}", file=sys.stderr)
        return 2
    for path in placed:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
