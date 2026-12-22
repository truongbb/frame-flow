"""Process start-up: verify the installed ML runtime and put it on the import path.

Runs from `bundle_env.configure_bundle_environment`, before anything imports an ML library.
The sidecar runs Python with `-I`, so PYTHONPATH and user site-packages are ignored; the
generation is appended to `sys.path` here (never `site.addsitedir`, so no `.pth` runs).
"""

from __future__ import annotations

import logging
import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from frameflow.ml_runtime.layout import (
    SITE_PACKAGES,
    ActivePointer,
    BundledMl,
    RuntimeStore,
    load_bundled_ml,
    verify_generation,
)

log = logging.getLogger(__name__)

LoadState = Literal["not_needed", "loaded", "missing", "mismatch", "damaged"]
# Package directories whose native libraries need the Windows DLL search path.
DLL_SUBDIRS = ("torch/lib", "torchaudio/lib", "ctranslate2", "onnxruntime/capi")


@dataclass(frozen=True)
class LoadResult:
    state: LoadState
    bundle: BundledMl | None
    store: RuntimeStore | None
    pointer: ActivePointer | None
    reason: str | None


LOAD_RESULT = LoadResult("not_needed", None, None, None, None)
IMPORT_FAILURE: str | None = None
# os.add_dll_directory unregisters the directory when its handle is released: keep them all.
_DLL_HANDLES: list[object] = []


def add_dll_directories(site_packages: Path) -> None:
    if platform.system() != "Windows":
        return
    for sub in DLL_SUBDIRS:
        directory = site_packages / sub
        if directory.is_dir():
            _DLL_HANDLES.append(os.add_dll_directory(str(directory)))  # type: ignore[attr-defined,unused-ignore]


def load_ml_runtime(bundle_dir: Path, root: Path) -> LoadResult:
    global LOAD_RESULT
    result = _load(bundle_dir, root)
    LOAD_RESULT = result
    if result.state not in ("not_needed", "loaded"):
        log.info("ML runtime not loaded: %s (%s)", result.state, result.reason or "-")
    return result


def _load(bundle_dir: Path, root: Path) -> LoadResult:
    bundle = load_bundled_ml(bundle_dir)
    if bundle is None:
        return LoadResult("not_needed", None, None, None, None)
    store = RuntimeStore(root)
    try:
        store.collect_garbage()
    except OSError as exc:
        log.warning("ML runtime cleanup failed: %s", type(exc).__name__)
    pointer = store.read_pointer()
    if pointer is None:
        return LoadResult("missing", bundle, store, None, None)
    if pointer.lock_id != bundle.lock_id:
        return LoadResult("mismatch", bundle, store, pointer, "installed for another app version")
    problem = verify_generation(store, pointer)
    if problem is not None:
        return LoadResult("damaged", bundle, store, pointer, problem)
    site_packages = store.generation_path(pointer) / SITE_PACKAGES
    add_dll_directories(site_packages)
    sys.path.append(str(site_packages))
    return LoadResult("loaded", bundle, store, pointer, None)


def report_import_failure(detail: str) -> None:
    """A backend failed to import although the runtime loaded: treat the install as damaged."""
    global IMPORT_FAILURE
    if LOAD_RESULT.state == "loaded":
        IMPORT_FAILURE = detail
