"""Ad-hoc signing of unsigned Mach-O files (macOS refuses to load unsigned arm64 code).

Shared by the build (bundled runtime) and the ML runtime install job (downloaded wheels).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

MACHO_MAGICS = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}


def adhoc_sign_unsigned_macho(root: Path, *, run=subprocess.run) -> list[Path]:  # type: ignore[no-untyped-def]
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
