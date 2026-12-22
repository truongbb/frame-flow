"""Child-process proof that an installed generation loads: `python -I -m frameflow.ml_runtime.smoke`.

argv: <site-packages> <JSON list of import names>. Exit 0 when every name imports and the
native libraries answer a trivial call; exit 1 (naming the failure) otherwise.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path


def _functional(name: str, module: object) -> None:
    if name == "onnxruntime":
        module.get_available_providers()  # type: ignore[attr-defined]
    elif name == "torch":
        module.zeros(1)  # type: ignore[attr-defined]


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: smoke <site-packages> <imports-json>", file=sys.stderr)
        return 2
    site = Path(argv[0])
    names = json.loads(argv[1])
    pth = next(site.rglob("*.pth"), None)
    if pth is not None:
        print(f"unexpected .pth file: {pth.name}", file=sys.stderr)
        return 1
    from frameflow.ml_runtime.loader import add_dll_directories

    add_dll_directories(site)
    sys.path.append(str(site))
    for name in names:
        try:
            _functional(name, importlib.import_module(name))
        except Exception as exc:  # noqa: BLE001 - any failure means the generation is unusable
            print(f"{name}: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
