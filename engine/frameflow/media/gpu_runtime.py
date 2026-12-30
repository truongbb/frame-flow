"""GPU support on Windows: the on-demand cuBLAS pack, the CUDA library lookup and the OCR
DirectML guard.

The locked CTranslate2 (Whisper) opens ``cublas64_12.dll`` at its first GPU computation. Its
Windows wheel is built without cuDNN, so cuBLAS 12 (``cublas64_12.dll`` + ``cublasLt64_12.dll``)
is all it needs. Those DLLs come from NVIDIA's CUDA toolkit, not from the graphics driver, so the
app offers them as a pack the user installs on demand (``runtime/on-demand/gpu-cuda.lock.txt``,
shipped in the Windows build only) into ``<app-data>/gpu-runtime``.

Loading the DLLs here by full path, before Whisper loads, makes CTranslate2's own
``LoadLibrary("cublas64_12.dll")`` find the already-loaded module, whatever PATH says.

Capability reports never import onnxruntime or ctranslate2: on Windows that would load their
DLLs from runtime-packages while the first-launch installer may be replacing them.
"""

from __future__ import annotations

import ctypes
import hashlib
import importlib.util
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

log = logging.getLogger(__name__)

PACK_LOCK = Path("runtime/on-demand/gpu-cuda.lock.txt")
PACK_FOLDER = "gpu-runtime"
# Load order matters: cublas64_12.dll imports cublasLt64_12.dll.
CUBLAS_DLLS = ("cublasLt64_12.dll", "cublas64_12.dll")
# Where the nvidia-* wheels put their DLLs inside the pip --target folder.
PACK_DLL_DIRS = ("nvidia/cublas/bin", "nvidia/cuda_nvrtc/bin")
MARKER_VERSION = 1
# The cuBLAS wheel downloads about 550 MB and unpacks to about 770 MB; pip keeps the download
# while it installs.
PACK_FREE_BYTES = 1_500_000_000

# A marker covers DirectML session creation and recognition. When
# it survives a restart, DirectML is disabled until the marker is cleared.
DML_INFLIGHT = "ocr-directml.inflight"
DML_DISABLED = "ocr-directml.disabled"
# Startups that found a leftover marker in a row. One can come from a power cut or an OS
# shutdown; DirectML is turned off only at the second, and a clean DirectML call resets it.
DML_STRIKES = "ocr-directml.strikes"
DML_STRIKES_TO_DISABLE = 2
FORCE_CPU_OCR_ENV = "FRAMEFLOW_FORCE_CPU_OCR"

PackStatus = Literal["unsupported", "not_installed", "installing", "ready", "failed"]


@dataclass(frozen=True)
class GpuPackState:
    status: PackStatus
    detail: str | None = None


@dataclass(frozen=True)
class CudaLibraries:
    ok: bool
    # Where cuBLAS was found ("GPU pack: <folder>", "CUDA toolkit: <folder>", "PATH").
    source: str | None = None
    reason: str | None = None


_configuration: tuple[Path, Path, Path] | None = None
_install_lock = threading.Lock()
_install_error: str | None = None
_found: CudaLibraries | None = None
_dll_dirs: dict[str, object] = {}
_handles: list[object] = []
_nvidia: tuple[str | None, float] | None = None  # (name, time of a negative probe)
_dml_lock = threading.Lock()
_dml_checked = False
_dml_attempts = 0
_dml_previous_failure: str | None = None
# Set once the engine is asked to stop: a forced stop that interrupts an OCR call on DirectML
# must not count as a driver crash on the next launch.
_dml_stopping = False
_dml_clean = False  # a DirectML call finished normally in this process (strikes reset)


def configure(resources_root: Path, app_root: Path, *, python_executable: Path) -> None:
    """Remember the bundle layout; on Windows put an installed pack's DLL folders in reach."""
    global _configuration
    _configuration = (resources_root, app_root, python_executable)
    if sys.platform == "win32":
        directml_disabled_reason()  # notice a DirectML crash in the previous run, and log it
        lock = _lock_path()
        if lock is not None and _pack_installed(lock, app_root / PACK_FOLDER):
            add_pack_dll_dirs()


def _app_root() -> Path | None:
    if _configuration is not None:
        return _configuration[1]
    value = os.environ.get("FRAMEFLOW_APP_DATA")
    return Path(value) if value else None


def _lock_path() -> Path | None:
    if _configuration is None:
        return None
    lock = _configuration[0] / PACK_LOCK
    return lock if lock.is_file() else None


def pack_dir() -> Path | None:
    return None if _configuration is None else _configuration[1] / PACK_FOLDER


def _marker_payload(lock: Path) -> dict[str, object]:
    return {"version": MARKER_VERSION, "lock": hashlib.sha256(lock.read_bytes()).hexdigest()}


def _pack_installed(lock: Path, folder: Path) -> bool:
    try:
        marker = json.loads((folder / ".installed.json").read_text(encoding="utf-8"))
        return bool(marker == _marker_payload(lock) and _has_cublas(folder / PACK_DLL_DIRS[0]))
    except (OSError, ValueError):
        return False


def _has_cublas(folder: Path) -> bool:
    return all((folder / name).is_file() for name in CUBLAS_DLLS)


def _pack_ready() -> bool:
    lock, folder = _lock_path(), pack_dir()
    return lock is not None and folder is not None and _pack_installed(lock, folder)


def _nvidia_smi() -> str | None:
    found = shutil.which("nvidia-smi")
    if found is None and sys.platform == "win32":
        # Modern drivers put it in System32; an app started before the driver was installed
        # may lack it on PATH.
        candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        found = str(candidate) if candidate.is_file() else None
    return found


def _probe_nvidia() -> str | None:
    executable = _nvidia_smi()
    if executable is None:
        return None
    try:
        result = subprocess.run(
            [executable, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits", "--id=0"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=5, check=False,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = (result.stdout or "").strip().splitlines() if result.returncode == 0 else []
    if not lines or not lines[0].strip():
        return None
    name, _, memory = lines[0].partition(",")
    try:
        return f"{name.strip()}, {round(float(memory) / 1024)} GB"
    except ValueError:
        return name.strip() or None


def nvidia_gpu_name() -> str | None:
    """The first NVIDIA GPU's name per nvidia-smi (None without an NVIDIA driver).

    A name is kept for the process; "none found" is asked again after a minute (a driver that
    was still starting, a timeout).
    """
    global _nvidia
    if sys.platform not in {"win32", "linux"}:
        return None
    if _nvidia is not None and (_nvidia[0] is not None or time.monotonic() - _nvidia[1] < 60):
        return _nvidia[0]
    name = _probe_nvidia()
    _nvidia = (name, time.monotonic())
    return name


def pack_offered() -> bool:
    """Only Windows builds ship the pack, and only a PC with an NVIDIA GPU can use it."""
    return sys.platform == "win32" and _lock_path() is not None and nvidia_gpu_name() is not None


def pack_state() -> GpuPackState:
    lock, folder = _lock_path(), pack_dir()
    if sys.platform != "win32":
        return GpuPackState("unsupported", "Only the Windows app uses the NVIDIA GPU pack.")
    if lock is None or folder is None:
        return GpuPackState("unsupported", "This build does not include the NVIDIA GPU pack.")
    if _install_lock.locked():
        return GpuPackState("installing")
    if _pack_installed(lock, folder):
        return GpuPackState("ready")
    if nvidia_gpu_name() is None:
        return GpuPackState("unsupported", "No NVIDIA GPU was found (nvidia-smi did not report one).")
    if _install_error is not None:
        return GpuPackState("failed", _install_error)
    return GpuPackState("not_installed")


def _run_pip(argv: list[str]) -> None:
    from frameflow.optional_runtime import _run_pip as run

    # Keep pip's unpacking and the finished pack on the filesystem whose space we checked.
    target = Path(argv[argv.index("--target") + 1])
    # Named so an interrupted install's leftover is cleaned up by the next one.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=f"{PACK_FOLDER}.tmp-") as temp:
        run(argv, temporary_dir=Path(temp))


def _remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


RENAME_ATTEMPTS = 3
RENAME_DELAY_S = 0.5


def _rename(source: Path, target: Path) -> None:
    """Rename a folder, retrying while Windows (an antivirus scan, Explorer) holds a file in it."""
    for attempt in range(RENAME_ATTEMPTS):
        try:
            source.rename(target)
            return
        except OSError as exc:
            if attempt + 1 == RENAME_ATTEMPTS:
                raise OSError(
                    f"Could not move {source.name} to {target.name} ({exc}); restart the app and retry"
                ) from exc
            time.sleep(RENAME_DELAY_S)


def install_pack() -> GpuPackState:
    """Start installing the pack in the background (a retry after a failure, too).

    pip installs into a staging folder next to ``gpu-runtime``; only a complete install is
    renamed into place, so an interrupted one never leaves half a pack where the app looks.
    """
    global _install_error
    lock, folder = _lock_path(), pack_dir()
    state = pack_state()
    if state.status not in {"not_installed", "failed"} or lock is None or folder is None:
        return state
    assert _configuration is not None
    python = _configuration[2]
    if not _install_lock.acquire(blocking=False):
        return GpuPackState("installing")
    _install_error = None

    def install() -> None:
        global _install_error
        from frameflow.optional_runtime import pip_install_locked

        staging = folder.with_name(f"{folder.name}.staging-{uuid.uuid4().hex[:8]}")
        old = folder.with_name(f"{folder.name}.old-{uuid.uuid4().hex[:8]}")
        try:
            folder.parent.mkdir(parents=True, exist_ok=True)
            for leftover in folder.parent.glob(f"{folder.name}.staging-*"):
                _remove_tree(leftover)
            for leftover in folder.parent.glob(f"{folder.name}.old-*"):
                _remove_tree(leftover)
            for leftover in folder.parent.glob(f"{folder.name}.tmp-*"):
                _remove_tree(leftover)
            free = shutil.disk_usage(folder.parent).free
            if free < PACK_FREE_BYTES:
                raise OSError(
                    f"Not enough free disk space: the GPU pack needs about 1.5 GB, "
                    f"{free / 1e9:.1f} GB is free"
                )
            staging.mkdir()
            requirements = staging / "gpu-cuda.lock.txt"
            shutil.copyfile(lock, requirements)
            payload = _marker_payload(requirements)
            pip_install_locked(python, requirements, staging, run=_run_pip, upgrade=True)
            if not _has_cublas(staging / PACK_DLL_DIRS[0]):
                raise OSError("The NVIDIA wheel did not install both cuBLAS 12 DLLs")
            requirements.unlink()
            (staging / ".installed.json").write_text(
                json.dumps(payload) + "\n", encoding="utf-8"
            )
            if folder.exists():
                _rename(folder, old)  # an outdated pack: never loaded by this process
            _rename(staging, folder)
            _remove_tree(old)
            add_pack_dll_dirs()
            log.info("NVIDIA GPU pack installed in %s", folder)
        except Exception as exc:  # noqa: BLE001 - kept for the UI
            from frameflow.logging.redaction import redact

            _remove_tree(staging)
            if old.exists() and not folder.exists():
                try:
                    old.rename(folder)
                except OSError:
                    log.warning("Could not restore previous NVIDIA GPU pack from %s", old)
            raw = exc.stderr if isinstance(exc, subprocess.CalledProcessError) else str(exc)
            text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or exc)
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            errors = [line for line in lines if line.startswith("ERROR:")]
            _install_error = redact((errors or lines or [type(exc).__name__])[-1])[:500]
            log.error("NVIDIA GPU pack installation failed: %s", _install_error)
        finally:
            _install_lock.release()

    try:
        threading.Thread(target=install, name="frameflow-gpu-pack", daemon=True).start()
    except BaseException:
        _install_lock.release()
        raise
    return GpuPackState("installing")


def _add_dll_dir(folder: Path) -> None:
    key = str(folder)
    if key in _dll_dirs:
        return
    add = getattr(os, "add_dll_directory", None)
    if add is not None:
        try:
            _dll_dirs[key] = add(key)  # keep the handle: closing it removes the folder again
        except OSError:
            log.warning("Could not add the DLL folder %s", folder)
            return
    else:
        _dll_dirs[key] = None
    # Native code that calls plain LoadLibrary (no LOAD_LIBRARY_SEARCH_* flags) reads PATH.
    path = os.environ.get("PATH", "")
    if key.lower() not in (p.lower() for p in path.split(os.pathsep)):
        os.environ["PATH"] = key + (os.pathsep + path if path else "")


def _pack_dll_dirs() -> list[Path]:
    """A completely installed pack's DLL folders (an interrupted install never counts)."""
    folder = pack_dir()
    if sys.platform != "win32" or folder is None or not _pack_ready():
        return []
    return [folder / sub for sub in PACK_DLL_DIRS if (folder / sub).is_dir()]


def add_pack_dll_dirs() -> list[Path]:
    """The installed pack's DLL folders, added to the DLL search path (Windows only)."""
    found = _pack_dll_dirs()
    for path in found:
        _add_dll_dir(path)
    return found


def _toolkit_bins() -> list[Path]:
    """CUDA 12 toolkit bin folders from the installer's variables (CUDA_PATH may be CUDA 11)."""
    names = sorted((n for n in os.environ if n.upper().startswith("CUDA_PATH_V12")), reverse=True)
    folders = []
    for name in [*names, "CUDA_PATH"]:
        value = os.environ.get(name)
        if value:
            folder = Path(value) / "bin"
            if folder.is_dir() and folder not in folders:
                folders.append(folder)
    return folders


def _load_library(path: str) -> None:
    if os.path.isabs(path):
        # Full path: the default flags also search the DLL's own folder for its imports.
        _handles.append(ctypes.WinDLL(path))  # type: ignore[attr-defined,unused-ignore]
    else:
        # winmode=0 is plain LoadLibrary, which searches PATH, as CTranslate2 does.
        _handles.append(ctypes.CDLL(path, winmode=0))


def find_cuda_libraries() -> CudaLibraries:
    """Load cuBLAS 12 for CTranslate2: the GPU pack first, then the CUDA toolkit, then PATH.

    A success is kept for the process; a failure is looked up again next time (the pack may have
    been installed meanwhile).
    """
    global _found
    if sys.platform != "win32":
        return CudaLibraries(True, "system")  # CTranslate2's own lookup (Linux); macOS has no CUDA
    if _found is not None:
        return _found
    candidates = [(path, "GPU pack") for path in add_pack_dll_dirs()]
    candidates += [(path, "CUDA toolkit") for path in _toolkit_bins()]
    problems: list[str] = []
    for folder, label in candidates:
        if not _has_cublas(folder):
            continue
        try:
            for name in CUBLAS_DLLS:
                _load_library(str(folder / name))
        except OSError as exc:
            problems.append(f"{folder}: {exc}")
            continue
        _found = CudaLibraries(True, f"{label}: {folder}")
        return _found
    try:
        _load_library(CUBLAS_DLLS[1])
        _found = CudaLibraries(True, "PATH")
        return _found
    except OSError:
        pass
    reason = (
        f"{CUBLAS_DLLS[1]} could not be loaded ({'; '.join(problems)})" if problems
        else f"{CUBLAS_DLLS[1]} not found; install the NVIDIA GPU pack"
    )
    return CudaLibraries(False, None, reason)


def locate_cublas() -> str | None:
    """Where cuBLAS 12 would be loaded from, without loading it or changing PATH (None: nowhere)."""
    if sys.platform != "win32":
        return None
    if _found is not None:
        return _found.source
    folders = [(path, "GPU pack") for path in _pack_dll_dirs()]
    folders += [(path, "CUDA toolkit") for path in _toolkit_bins()]
    for folder, label in folders:
        if _has_cublas(folder):
            return f"{label}: {folder}"
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and (Path(entry) / CUBLAS_DLLS[1]).is_file():
            return f"PATH: {entry}"
    return None


# --- OCR on DirectML: the crash-loop guard ---------------------------------------------------


def _dml_file(name: str) -> Path | None:
    root = _app_root()
    return None if root is None else root / name


def _check_previous_dml_crash() -> None:
    """Once per process: a DirectML marker left by an earlier process counts as a strike; two
    startups in a row with one turn DirectML off until it is re-enabled in Diagnostics."""
    global _dml_checked, _dml_previous_failure
    if _dml_checked:
        return
    _dml_checked = True
    inflight, disabled, strikes_file = (
        _dml_file(DML_INFLIGHT), _dml_file(DML_DISABLED), _dml_file(DML_STRIKES)
    )
    if inflight is None or disabled is None or strikes_file is None or not inflight.is_file():
        return
    try:
        started = inflight.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        started = ""
    try:
        strikes = int(strikes_file.read_text(encoding="utf-8").strip() or 0) + 1
    except (OSError, ValueError):
        strikes = 1
    detail = f" ({started})" if started else ""
    try:
        inflight.unlink(missing_ok=True)
        if strikes < DML_STRIKES_TO_DISABLE:
            strikes_file.write_text(f"{strikes}\n", encoding="utf-8")
        else:
            strikes_file.unlink(missing_ok=True)
    except OSError:
        log.warning("Could not update the DirectML crash guard in %s", inflight.parent)
    if strikes < DML_STRIKES_TO_DISABLE:
        log.warning(
            "OCR: the engine stopped during DirectML OCR%s (power loss, OS shutdown or a driver "
            "crash); DirectML stays on, and is turned off if this happens again", detail,
        )
        return
    _dml_previous_failure = reason = (
        f"The engine stopped during DirectML OCR twice in a row{detail}; OCR stays on the CPU "
        "until DirectML is re-enabled in Diagnostics"
    )
    try:
        disabled.write_text(reason + "\n", encoding="utf-8")
    except OSError:
        log.warning("Could not record the DirectML crash guard in %s", disabled.parent)
    log.warning("OCR: DirectML disabled: %s", reason)


def directml_disabled_reason() -> str | None:
    """Why OCR must not use DirectML (an env switch or a crash in an earlier run), else None."""
    if os.environ.get(FORCE_CPU_OCR_ENV, "").strip().lower() in {"1", "true", "yes", "on"}:
        return f"{FORCE_CPU_OCR_ENV}=1 is set"
    if sys.platform != "win32":
        return None
    with _dml_lock:
        _check_previous_dml_crash()
        if _dml_previous_failure is not None:
            return _dml_previous_failure
    disabled = _dml_file(DML_DISABLED)
    if disabled is None or not disabled.is_file():
        return None
    try:
        return disabled.read_text(encoding="utf-8", errors="replace").strip() or "DirectML was turned off"
    except OSError:
        return "DirectML was turned off"


@contextmanager
def directml_attempt(*, recognition: bool = False) -> Iterator[None]:
    """Keep a marker on disk across native DirectML calls (overlapping jobs share it).

    A marker that cannot be written only loses the guard: DirectML itself is not at fault.
    The first recognition that finishes normally proves the driver and resets the strikes.
    """
    global _dml_attempts, _dml_clean
    inflight = _dml_file(DML_INFLIGHT)
    if inflight is None or _dml_stopping:
        yield
        return
    with _dml_lock:
        if _dml_attempts == 0 and not _dml_stopping:
            try:
                inflight.parent.mkdir(parents=True, exist_ok=True)
                inflight.write_text(
                    f"pid {os.getpid()}, {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8"
                )
            except OSError as exc:
                log.warning("OCR: DirectML crash guard not written (%s); continuing without it", exc)
        _dml_attempts += 1
    clean = False
    try:
        yield
        clean = True
    finally:
        with _dml_lock:
            _dml_attempts -= 1
            if _dml_attempts == 0 and not _dml_stopping:
                try:
                    inflight.unlink(missing_ok=True)
                except OSError:
                    log.warning("Could not remove the DirectML crash guard %s", inflight)
            if clean and recognition and not _dml_clean:
                _dml_clean = True  # this machine's driver survives DirectML: forget old strikes
                strikes = _dml_file(DML_STRIKES)
                if strikes is not None:
                    try:
                        strikes.unlink(missing_ok=True)
                    except OSError:
                        log.warning("Could not reset the DirectML strike count %s", strikes)


def reset_directml() -> None:
    """Re-enable DirectML (Diagnostics): forget earlier crashes and this process's failure."""
    global _dml_previous_failure
    with _dml_lock:
        _dml_previous_failure = None
        for name in (DML_DISABLED, DML_STRIKES) + (() if _dml_attempts else (DML_INFLIGHT,)):
            path = _dml_file(name)
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    log.warning("Could not remove %s", path)
    from frameflow.media.extraction.backends import rapidocr

    rapidocr._gpu_failed.pop("dml", None)
    log.info("OCR: DirectML re-enabled from Diagnostics")


def directml_engine_stopping() -> None:
    """The engine is shutting down (request or parent gone): drop the crash marker for good.

    The desktop app force-stops the engine 5 s after asking it to quit; an OCR call still inside
    DirectML then would otherwise leave the marker and turn DirectML off on the next launch.
    """
    global _dml_stopping
    with _dml_lock:
        _dml_stopping = True
        inflight = _dml_file(DML_INFLIGHT)
        if inflight is not None:
            try:
                inflight.unlink(missing_ok=True)
            except OSError:
                log.warning("Could not remove the DirectML crash guard %s", inflight)


# --- Capability reports (never import onnxruntime or ctranslate2) ------------------------------


@dataclass(frozen=True)
class DeviceReport:
    device: str  # "directml", "cuda" or "cpu"
    detail: str | None = None


def _libraries_pending() -> str | None:
    from frameflow.optional_runtime import installation_state

    state = installation_state()
    if state.status == "installing":
        return "local processing libraries are still installing"
    if state.status == "failed":
        return "local processing libraries could not be installed"
    return None  # "ready", or "not_needed" (a development environment)


def directml_build_installed() -> bool:
    """onnxruntime is the DirectML build: located by file, never imported."""
    try:
        spec = importlib.util.find_spec("onnxruntime")
    except (ImportError, ValueError):
        return False
    if spec is None or spec.origin is None:
        return False
    return (Path(spec.origin).parent / "capi" / "DirectML.dll").is_file()


def directml_label() -> str:
    # ORT 1.24.4 sorts DXCore GPU adapters by HighPerformance when no device is specified.
    return "DirectML (high-performance adapter)"


def ocr_device_report() -> DeviceReport:
    """The device the next OCR session would use, and why when it is the CPU."""
    if sys.platform == "darwin":
        return DeviceReport("cpu", "macOS: OCR runs on the CPU")
    if sys.platform != "win32":
        return DeviceReport("cpu", "no GPU execution provider in onnxruntime")
    if pending := _libraries_pending():
        return DeviceReport("cpu", pending)
    if reason := directml_disabled_reason():
        return DeviceReport("cpu", reason)
    from frameflow.media.extraction.backends import rapidocr

    if failed := rapidocr._gpu_failed.get("dml"):
        return DeviceReport("cpu", failed)
    if not directml_build_installed():
        return DeviceReport("cpu", "onnxruntime is not the DirectML build (DirectML.dll missing)")
    return DeviceReport("directml", directml_label())


def asr_device_report() -> DeviceReport:
    """The device the next Whisper load would use, and why when it is the CPU."""
    if sys.platform == "darwin":
        return DeviceReport("cpu", "macOS: CTranslate2 has no GPU backend")
    if pending := _libraries_pending():
        return DeviceReport("cpu", pending)
    from frameflow.media.extraction.backends import faster_whisper

    if faster_whisper._gpu_failed:
        return DeviceReport("cpu", "GPU failed earlier in this session; see the engine log")
    if nvidia_gpu_name() is None:
        return DeviceReport("cpu", "no NVIDIA GPU found (nvidia-smi did not report one)")
    if sys.platform != "win32":
        return DeviceReport("cuda")
    source = locate_cublas()
    if source is None:
        return DeviceReport("cpu", f"{CUBLAS_DLLS[1]} not found; install the NVIDIA GPU pack")
    return DeviceReport("cuda", f"cuBLAS from {source}")
