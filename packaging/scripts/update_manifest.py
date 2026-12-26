"""Create Tauri's updater feed from a complete, signed GitHub release staging folder."""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from set_version import parse_version


def create_manifest(assets: Path, tag: str, repository: str, notes: str = "") -> dict:
    version = parse_version(tag)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("Expected an owner/repository identifier")
    platforms = {}
    for target, pattern in [
        ("windows-x86_64", "*-windows-x64-setup.exe"),
        ("darwin-aarch64", "*.app.tar.gz"),
    ]:
        candidates = list(assets.glob(pattern))
        if len(candidates) != 1:
            raise ValueError(f"Expected one {target} package, found {len(candidates)}")
        package = candidates[0]
        if package.stat().st_size == 0:
            raise ValueError(f"Empty updater package: {package.name}")
        signature = Path(str(package) + ".sig").read_text(encoding="utf-8").strip()
        if not signature:
            raise ValueError(f"Empty signature for {package.name}")
        platforms[target] = {
            "url": f"https://github.com/{repository}/releases/download/{quote(tag, safe='')}/{quote(package.name, safe='')}",
            "signature": signature,
        }
    return {
        "version": version,
        "notes": notes,
        "pub_date": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "platforms": platforms,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--notes-file", type=Path)
    args = parser.parse_args()
    notes = args.notes_file.read_text(encoding="utf-8") if args.notes_file else ""
    manifest = create_manifest(args.assets, args.tag, args.repository, notes)
    (args.assets / "latest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
