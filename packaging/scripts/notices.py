"""Deterministic notices for bundled binaries and Python packages."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PackageNotice:
    name: str
    version: str
    license: str
    license_texts: tuple[str, ...]


@dataclass(frozen=True)
class BinaryNotice:
    name: str
    version: str
    license: str
    source_url: str
    build_info: str


def _license(value: str) -> str:
    return value.strip() or "UNKNOWN — review before distribution"


def render_notices(packages: list[PackageNotice] | tuple[PackageNotice, ...], binaries: list[BinaryNotice] | tuple[BinaryNotice, ...]) -> str:
    lines = ["FrameFlow third-party notices", "", "## Binaries", ""]
    for item in sorted(binaries, key=lambda x: (x.name.lower(), x.version)):
        lines += [f"### {item.name} {item.version}", f"License: {_license(item.license)}", f"Source: {item.source_url}", item.build_info, ""]
    lines += ["## Python packages", ""]
    for item in sorted(packages, key=lambda x: (x.name.lower(), x.version)):
        lines += [f"### {item.name} {item.version}", f"License: {_license(item.license)}", *item.license_texts, ""]
    return "\n".join(lines).rstrip() + "\n"


def collect_package_notices(python_executable: Path) -> list[PackageNotice]:
    script = '''import importlib.metadata as m, json
rows = []
for d in m.distributions():
    texts = []
    for file in d.files or []:
        if any(part.upper().startswith(("LICENSE", "COPYING", "NOTICE", "OFL")) for part in file.parts):
            p = d.locate_file(file)
            if p.is_file() and p.stat().st_size <= 2 * 1024 * 1024:
                texts.append(p.read_text(encoding="utf-8", errors="replace"))
    rows.append({"name":d.metadata.get("Name",d.name), "version":d.version, "license":d.metadata.get("License-Expression",d.metadata.get("License","")), "texts":texts})
print(json.dumps(rows))'''
    result = subprocess.run([str(python_executable), "-I", "-c", script], check=True, capture_output=True, text=True)
    values: list[dict[str, Any]] = json.loads(result.stdout)
    return [PackageNotice(str(value["name"]), str(value["version"]), _license(str(value.get("license", ""))), tuple(value.get("texts", []))) for value in values]
