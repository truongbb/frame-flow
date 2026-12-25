"""Write a release version into every file the built app takes its version from.

    python packaging/scripts/set_version.py v1.2.0

The release workflow runs this on a tag build, so the installer name, the app and its About
page all carry the tag's version. The change is made in the build's checkout, not committed.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Each pattern must match exactly once, so a moved version line fails the build instead of
# shipping the old number.
VERSION_LINES = {
    # Installer name, macOS bundle, Windows executable and the sidebar.
    "apps/desktop/src-tauri/tauri.conf.json": rb'(?m)^(  "version": ")[^"]+(")',
    # Bundled runtime manifest and engine wheel.
    "pyproject.toml": rb'(?m)^(version = ")[^"]+(")',
    # Must agree with pyproject.toml, or uv resolves the lock again.
    "uv.lock": rb'(?m)^(name = "frameflow"\r?\nversion = ")[^"]+(")',
    # About page.
    "engine/frameflow/__init__.py": rb'(?m)^(__version__ = ")[^"]+(")',
}


def parse_version(tag: str) -> str:
    match = re.fullmatch(r"v?((?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2})", tag)
    if match is None:
        raise ValueError(f"Not a vMAJOR.MINOR.PATCH version: {tag!r}")
    return match[1]


def set_version(tag: str, repo_root: Path = REPO_ROOT) -> str:
    version = parse_version(tag)
    changed: dict[Path, bytes] = {}
    for name, pattern in VERSION_LINES.items():
        path = repo_root / name
        text, count = re.subn(pattern, rb"\g<1>" + version.encode() + rb"\g<2>", path.read_bytes())
        if count != 1:
            raise ValueError(f"Expected one version line in {name}, found {count}")
        changed[path] = text
    for path, text in changed.items():
        path.write_bytes(text)
    return version


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) != 1:
        print("usage: set_version.py vMAJOR.MINOR.PATCH", file=sys.stderr)
        return 2
    try:
        print(f"FrameFlow version set to {set_version(args[0])}")
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
