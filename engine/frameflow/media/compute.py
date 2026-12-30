"""Per-job accelerator admission, shared by optional inference engines and FFmpeg.

Backend capability probes remain authoritative: a graphics card alone does not imply that
PyTorch, CTranslate2 or ONNX Runtime has a working GPU provider. Claims last for the job so
its live model cannot be displaced by another video. Contenders choose CPU without waiting.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from frameflow.jobs.priority import background_flags

log = logging.getLogger(__name__)
_inference = threading.BoundedSemaphore(1)
_encoding = threading.BoundedSemaphore(2)
# OCR on DirectML (Windows): small sessions that share the GPU with Whisper/Ollama; at most this
# many videos run OCR on it at once so a 4-6 GB card keeps room for the speech model.
DML_SLOTS = 2
_dml = threading.BoundedSemaphore(DML_SLOTS)


@dataclass
class TaskCompute:
    isolated: bool
    devices: dict[str, str] = field(default_factory=dict)
    claims: list[threading.BoundedSemaphore] = field(default_factory=list)
    # Per claimed device: its gate and how many of this job's backends use it.
    gates: dict[str, threading.BoundedSemaphore] = field(default_factory=dict)
    holders: dict[str, int] = field(default_factory=dict)
    resource_policy: object | None = None
    # The worker's CPU thread share for this job; None means the whole processor.
    cpu_threads: int | None = None
    # The job's cancel token (``raise_if_cancelled``), for waits inside backends.
    cancel: object | None = None
    # Model loads in progress (including waiting for a load slot) / at least one finished:
    # the worker counts the job's memory as not yet visible until its models are in.
    models_loading: int = 0
    models_loaded: bool = False


_task: ContextVar[TaskCompute | None] = ContextVar("task_compute", default=None)


def current_task() -> TaskCompute | None:
    return _task.get()


@contextmanager
def task_compute_scope(
    *, isolated: bool = False, cpu_threads: int | None = None, cancel: object | None = None
) -> Iterator[TaskCompute]:
    task = TaskCompute(isolated, cpu_threads=cpu_threads, cancel=cancel)
    token = _task.set(task)
    try:
        yield task
    finally:
        for claim in reversed(task.claims):
            claim.release()
        task.claims.clear()
        task.gates.clear()
        task.holders.clear()
        _task.reset(token)


def job_cpu_threads() -> int:
    """CPU threads one model session of the current job may use.

    Parallel CPU-heavy jobs each get a share of the physical cores instead of every session
    sizing itself to the whole machine (which made two OCR jobs fight over every core).
    """
    from frameflow.jobs.priority import physical_cores

    cores = physical_cores()
    task = _task.get()
    if task is None or task.cpu_threads is None:
        return cores
    return max(1, min(cores, task.cpu_threads))


def nvidia_has_headroom() -> bool:
    """Best-effort external-load signal; backend allocation still validates actual support.

    Some drivers do not ship nvidia-smi or expose utilization (e.g. WDDM). In that case
    let the engine attempt initialization and use its ordinary CPU fallback on failure.
    """
    if sys.platform not in {"win32", "linux"}:
        return True
    executable = shutil.which("nvidia-smi")
    if executable is None:
        return True
    try:
        result = subprocess.run(
            [executable, "--query-gpu=memory.free,utilization.gpu", "--format=csv,noheader,nounits", "--id=0"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=2,
            creationflags=background_flags(),
            check=False,
        )
        if result.returncode:
            return True
        free_mb, utilization = (float(v.strip()) for v in result.stdout.decode().strip().split(","))
        return free_mb >= 1024 and utilization < 90
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return True


def choose_accelerator(preferred: str, *, encoding: bool = False) -> str:
    """Reserve a compatible device or return CPU immediately when its budget is busy."""
    if preferred == "cpu":
        return "cpu"
    task = _task.get()
    if task is None:
        return preferred
    if preferred in task.devices:
        device = task.devices[preferred]
        if device in task.holders:
            task.holders[device] += 1  # another backend of this job shares the claim
        return device
    gate = _encoding if encoding else _dml if preferred == "dml" else _inference
    if not gate.acquire(blocking=False):
        task.devices[preferred] = "cpu"
        log.info("Compute device for %s: cpu (accelerator slots busy)", preferred)
        return "cpu"
    # DirectML selects its own graphics adapter, which may be different from NVIDIA device 0.
    if preferred in {"cuda", "h264_nvenc"} and not nvidia_has_headroom():
        gate.release()
        task.devices[preferred] = "cpu"
        log.info("Compute device for %s: cpu (GPU memory/utilization pressure)", preferred)
        return "cpu"
    task.claims.append(gate)
    task.gates[preferred] = gate
    task.holders[preferred] = 1
    task.devices[preferred] = preferred
    # OCR's few-hundred-MB DirectML sessions do not justify evicting Ollama's model.
    if not encoding and preferred != "dml":
        from frameflow.media.local_resources import unload_for_accelerator

        unload_for_accelerator()
    log.info("Compute device: %s", preferred)
    return preferred


def release_accelerator(device: str) -> None:
    """One backend of this job no longer uses ``device``; the last one returns the claim."""
    task = _task.get()
    if task is None or task.holders.get(device, 0) <= 0:
        return
    task.holders[device] -= 1
    if task.holders[device] == 0:
        del task.holders[device]
        gate = task.gates.pop(device)
        task.claims.remove(gate)
        gate.release()


def prefer_cpu(failed_device: str | None = None) -> None:
    """Keep a failed accelerator out of this job's subsequent model loads.

    With ``failed_device`` the failed backend also hands back its share of that claim; other
    backends of the job that still run on the device keep it.
    """
    task = _task.get()
    if task is not None:
        for preferred in ("cuda", "mps", "h264_nvenc", "dml"):
            task.devices[preferred] = "cpu"
        if failed_device is not None:
            release_accelerator(failed_device)


def torch_cpu_reason(torch: object) -> str:
    """Why PyTorch has no CUDA here, for the device log line."""
    if getattr(getattr(torch, "version", None), "cuda", None) is None:
        return "this PyTorch build has no CUDA support"  # the PyPI wheels for Windows/macOS
    return "PyTorch sees no usable CUDA device"


def torch_device(torch: object, *, step: str = "Torch") -> str:
    """CUDA on NVIDIA runtimes, Metal on supported macOS runtimes, otherwise CPU."""
    cuda = getattr(torch, "cuda", None)
    if cuda is not None and cuda.is_available():
        device = choose_accelerator("cuda")
        log.info("%s: %s", step, device if device == "cuda" else "CPU (GPU busy or low GPU memory)")
        return device
    mps = getattr(getattr(torch, "backends", None), "mps", None)
    if sys.platform == "darwin" and mps is not None and mps.is_available():
        device = choose_accelerator("mps")
        log.info("%s: %s", step, device if device == "mps" else "CPU (GPU busy)")
        return device
    log.info("%s: CPU (%s)", step, torch_cpu_reason(torch))
    return "cpu"


@contextmanager
def external_gpu_scope(cancel: object | None = None) -> Iterator[None]:
    """Ollama cannot be routed to CPU per request, so give it exclusive inference access."""
    while not _inference.acquire(timeout=0.25):
        if cancel is not None:
            cancel.raise_if_cancelled()  # type: ignore[attr-defined]
    try:
        yield
    finally:
        _inference.release()
