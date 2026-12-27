"""VieNeu-TTS client: owns one worker process (``vieneu_worker.py``) and talks JSON lines to it.

VieNeu's libraries live in an isolated package folder (see ``vieneu_runtime``) and run in a
separate interpreter started with ``-I -S -B``, so they never mix with the app's own stack.
The engine is owned by the HeavyModelLease like the in-process engines: a dead or hung worker
surfaces as ``RuntimeError`` (the lease evicts the engine, the next load starts a fresh worker),
an out-of-memory reply as ``MemoryError``.

A VieNeu reinstall from Models swaps the package folder while a worker may still be running from
the old one. The engine records the folder's identity (inode + install marker) at spawn and
checks it before every request; when it changed, the old worker is stopped and a fresh one is
started from the new folder before the request is sent.

Recipe: CPU (ONNX), seeded per chunk, ``VIENEU_TEMPERATURE``/``VIENEU_TOP_K``/``VIENEU_TOP_P``
(applied by the worker), chunks joined with ``VIENEU_GAP_MS`` of silence, peak limited to
``PEAK_LIMIT``, 48 kHz PCM16 output.
"""

from __future__ import annotations

import json
import logging
import queue
import shutil
import subprocess
import tempfile
import threading
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from frameflow.jobs.priority import background_flags, lower_priority
from frameflow.media.tts_local.engine import pcm16_wav
from frameflow.media.tts_local.identity import PEAK_LIMIT, VIENEU_GAP_MS, VIENEU_OUTPUT_RATE
from frameflow.media.tts_local.vieneu_runtime import MARKER_NAME
from frameflow.runtime import detect_runtime

log = logging.getLogger(__name__)

WORKER_SCRIPT = Path(__file__).with_name("vieneu_worker.py")
QUIT_WAIT_S = 5.0
STDERR_TAIL_LINES = 50
STOPPED = "VieNeu-TTS worker stopped unexpectedly"
NO_RESPONSE = "VieNeu-TTS did not respond"

_EOF = object()


@dataclass(frozen=True)
class _Reference:
    path: Path


def _packages_identity(packages: Path) -> tuple[int, str | None]:
    """Changes whenever the package folder is swapped (new inode) or reinstalled (new marker)."""
    try:
        inode = packages.stat().st_ino
    except OSError:
        inode = -1
    try:
        marker: str | None = (packages / MARKER_NAME).read_text(encoding="utf-8")
    except OSError:
        marker = None
    return inode, marker


def _read_wav(path: Path) -> tuple[Any, int]:
    """Mono float32 samples + rate; soundfile when installed, else stdlib ``wave`` (PCM16)."""
    import numpy as np

    try:
        import soundfile as sf  # type: ignore[import-not-found]
    except ImportError:
        sf = None
    if sf is not None:
        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
        return np.asarray(data, dtype=np.float32).mean(axis=1), int(rate)
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("VieNeu-TTS returned audio in an unsupported format")
        channels, rate = w.getnchannels(), w.getframerate()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    samples = pcm.astype(np.float32) / 32768.0
    return samples.reshape(-1, channels).mean(axis=1), int(rate)


def _parse_reply(line: str) -> dict[str, Any] | None:
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


class VieneuEngine:
    """Client for one VieNeu worker process; used sequentially by the clone loop."""

    device = "cpu"

    def __init__(
        self,
        argv: list[str],
        packages: Path,
        timeout_s: float,
        work_dir: Path,
    ) -> None:
        self._argv = argv
        self._packages = packages
        self._timeout_s = timeout_s
        self._work_dir = work_dir
        self._lock = threading.Lock()
        self._voice_path: Path | None = None
        self._counter = 0
        self._closed = False
        self._replies: queue.Queue[object] = queue.Queue()
        self._stderr_tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        self._identity: tuple[int, str | None] = (-1, None)
        self.process: subprocess.Popen[str]

    @classmethod
    def load(
        cls,
        model_dir: Path,
        *,
        packages: Path,
        python: Path | None = None,
        timeout_s: float = 300,
        work_dir: Path | None = None,
    ) -> VieneuEngine:
        """Start a worker against ``packages`` and wait until it has loaded the model."""
        interpreter = python if python is not None else Path(detect_runtime().executable)
        argv = [
            str(interpreter),
            "-I",
            "-S",
            "-B",
            str(WORKER_SCRIPT),
            "--packages",
            str(packages),
            "--model-dir",
            str(model_dir),
        ]
        if work_dir is not None:
            work_dir.mkdir(parents=True, exist_ok=True)
        scratch = Path(tempfile.mkdtemp(prefix="vieneu-", dir=work_dir))
        engine = cls(argv, packages, timeout_s, scratch)
        try:
            engine._spawn()
        except BaseException:
            engine.close()
            raise
        return engine

    # -- worker process -------------------------------------------------------------------
    def _spawn(self) -> None:
        self._identity = _packages_identity(self._packages)
        self._replies = queue.Queue()
        self._voice_path = None
        self.process = subprocess.Popen(
            self._argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=str(self._work_dir),
            creationflags=background_flags(),
        )
        lower_priority(self.process.pid)
        process, replies = self.process, self._replies
        threading.Thread(target=self._pump_stdout, args=(process, replies), daemon=True).start()
        threading.Thread(target=self._pump_stderr, args=(process,), daemon=True).start()
        self._await_reply()

    @staticmethod
    def _pump_stdout(process: subprocess.Popen[str], replies: queue.Queue[object]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            replies.put(line)
        replies.put(_EOF)

    def _pump_stderr(self, process: subprocess.Popen[str]) -> None:
        assert process.stderr is not None
        for line in process.stderr:
            self._stderr_tail.append(line.rstrip("\n"))

    def _kill(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        try:
            self.process.wait(timeout=QUIT_WAIT_S)
        except subprocess.TimeoutExpired:
            log.warning("VieNeu-TTS worker %s did not exit after kill", self.process.pid)

    def _stopped(self) -> RuntimeError:
        self._kill()
        if self._stderr_tail:
            log.warning("VieNeu-TTS worker stderr:\n%s", "\n".join(self._stderr_tail))
        return RuntimeError(STOPPED)

    def _await_reply(self) -> dict[str, Any]:
        try:
            item = self._replies.get(timeout=self._timeout_s)
        except queue.Empty:
            self._kill()
            raise RuntimeError(NO_RESPONSE) from None
        if item is _EOF:
            raise self._stopped()
        reply = _parse_reply(str(item))
        if reply is None:
            self._kill()
            raise RuntimeError(f"VieNeu-TTS failed: malformed reply {str(item)[:200]!r}")
        if not reply.get("ok"):
            error = str(reply.get("error") or "unknown error")
            if reply.get("type") == "MemoryError":
                raise MemoryError(error)
            raise RuntimeError(f"VieNeu-TTS failed: {error}")
        return reply

    def _ensure_current_worker(self) -> None:
        """Restart the worker when the package folder was reinstalled under it."""
        if _packages_identity(self._packages) == self._identity:
            return
        log.info("VieNeu-TTS libraries changed on disk; restarting the worker")
        self._stop_worker()
        self._spawn()

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._closed:
            raise RuntimeError("VieNeu-TTS engine is closed")
        if self.process.poll() is not None:
            raise self._stopped()
        assert self.process.stdin is not None
        try:
            self.process.stdin.write(json.dumps(payload) + "\n")
            self.process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            raise self._stopped() from None
        return self._await_reply()

    def _stop_worker(self) -> None:
        process = self.process
        if process.poll() is None:
            try:
                assert process.stdin is not None
                process.stdin.write(json.dumps({"op": "quit"}) + "\n")
                process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            try:
                process.wait(timeout=QUIT_WAIT_S)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=QUIT_WAIT_S)
                except subprocess.TimeoutExpired:
                    log.warning("VieNeu-TTS worker %s did not exit after kill", process.pid)
        for stream in (process.stdin, process.stdout, process.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass

    # -- LocalTtsEngine ---------------------------------------------------------------------
    def _register(self, path: Path) -> None:
        self._ensure_current_worker()
        if self._voice_path == path:
            return
        self._voice_path = None
        self._request({"op": "voice", "path": str(path)})
        self._voice_path = path

    def load_reference(self, path: Path, transcript: str) -> object:
        """Register the reference clip with the worker; VieNeu ignores the transcript."""
        reference = _Reference(Path(path).resolve())
        with self._lock:
            self._register(reference.path)
        return reference

    def infer_chunk(self, text: str, reference: object, *, seed: int) -> object:
        import numpy as np

        if not isinstance(reference, _Reference):
            raise TypeError("reference must come from VieneuEngine.load_reference")
        with self._lock:
            self._register(reference.path)
            self._counter += 1
            out = self._work_dir / f"chunk-{self._counter}.wav"
            try:
                self._request({"op": "infer", "text": text, "seed": int(seed), "out": str(out)})
                samples, rate = _read_wav(out)
            finally:
                out.unlink(missing_ok=True)
        if rate != VIENEU_OUTPUT_RATE:
            raise ValueError(f"VieNeu-TTS returned {rate} Hz audio, expected {VIENEU_OUTPUT_RATE}")
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        if samples.size == 0 or not np.all(np.isfinite(samples)):
            raise ValueError("VieNeu-TTS returned unusable audio")
        return samples

    def encode(self, parts: list[object]) -> bytes:
        import numpy as np

        if not parts:
            raise ValueError("VieNeu-TTS produced no audio to encode")
        gap = np.zeros(VIENEU_OUTPUT_RATE * VIENEU_GAP_MS // 1000, dtype=np.float32)
        pieces: list[Any] = []
        for index, part in enumerate(parts):
            if index:
                pieces.append(gap)
            pieces.append(np.asarray(part, dtype=np.float32).reshape(-1))
        samples = np.concatenate(pieces)
        peak = float(np.abs(samples).max()) if samples.size else 0.0
        if peak > 0:
            samples = samples * min(1.0, PEAK_LIMIT / peak)
        return pcm16_wav(samples, VIENEU_OUTPUT_RATE)

    def close(self) -> None:
        """Ask the worker to quit, kill it after 5 s, remove scratch files. Idempotent."""
        if not self._lock.acquire(timeout=QUIT_WAIT_S):
            # An inference request owns the lock while waiting for the worker. Terminating
            # it wakes the reader so shutdown need not wait for the full request timeout.
            if hasattr(self, "process"):
                self._kill()
            self._lock.acquire()
        try:
            if self._closed:
                return
            self._closed = True
            if hasattr(self, "process"):
                self._stop_worker()
            shutil.rmtree(self._work_dir, ignore_errors=True)
        finally:
            self._lock.release()
