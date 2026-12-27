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


@dataclass
class TaskCompute:
    isolated: bool
    devices: dict[str, str] = field(default_factory=dict)
    claims: list[threading.BoundedSemaphore] = field(default_factory=list)
    resource_policy: object | None = None


_task: ContextVar[TaskCompute | None] = ContextVar("task_compute", default=None)


def current_task() -> TaskCompute | None:
    return _task.get()


@contextmanager
def task_compute_scope(*, isolated: bool = False) -> Iterator[None]:
    task = TaskCompute(isolated)
    token = _task.set(task)
    try:
        yield
    finally:
        for claim in reversed(task.claims):
            claim.release()
        _task.reset(token)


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
        return task.devices[preferred]
    gate = _encoding if encoding else _inference
    if not gate.acquire(blocking=False):
        task.devices[preferred] = "cpu"
        log.info("Compute device: cpu (accelerator slots busy)")
        return "cpu"
    if preferred in {"cuda", "h264_nvenc"} and not nvidia_has_headroom():
        gate.release()
        task.devices[preferred] = "cpu"
        log.info("Compute device: cpu (GPU memory/utilization pressure)")
        return "cpu"
    task.claims.append(gate)
    task.devices[preferred] = preferred
    if not encoding:
        from frameflow.media.local_resources import unload_for_accelerator

        unload_for_accelerator()
    log.info("Compute device: %s", preferred)
    return preferred


def prefer_cpu() -> None:
    """Keep a failed accelerator out of this job's subsequent model loads."""
    task = _task.get()
    if task is not None:
        for preferred in ("cuda", "mps", "h264_nvenc", "dml"):
            task.devices[preferred] = "cpu"


def torch_device(torch: object) -> str:
    """CUDA on NVIDIA runtimes, Metal on supported macOS runtimes, otherwise CPU."""
    cuda = getattr(torch, "cuda", None)
    if cuda is not None and cuda.is_available():
        return choose_accelerator("cuda")
    mps = getattr(getattr(torch, "backends", None), "mps", None)
    if sys.platform == "darwin" and mps is not None and mps.is_available():
        return choose_accelerator("mps")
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
