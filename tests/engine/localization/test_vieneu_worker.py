"""VieNeu worker process + client engine, against a fake ``vieneu`` package (no model, no torch).

The worker runs as a real subprocess (``-I -S -B``) so isolation, the stdout protocol, crashes
and timeouts are exercised for real; only the library is fake.
"""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from frameflow.media.tts_local import identity, vieneu_worker
from frameflow.media.tts_local.engine import is_out_of_memory
from frameflow.media.tts_local.vieneu_engine import WORKER_SCRIPT, VieneuEngine

FAKE = Path(__file__).parent / "fake_vieneu"
PYTHON = Path(sys.executable)


def _packages(tmp_path: Path, name: str = "packages", **flags: Any) -> Path:
    packages = tmp_path / name
    shutil.copytree(FAKE, packages, ignore=shutil.ignore_patterns("__pycache__"))
    _set_flags(packages, **flags)
    return packages


def _set_flags(packages: Path, **flags: Any) -> None:
    (packages / "flags.json").write_text(json.dumps(flags), encoding="utf-8")


def _ref_wav(tmp_path: Path) -> Path:
    path = tmp_path / "ref.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\x00\x00" * 24000 * 4)
    return path


def _load(tmp_path: Path, packages: Path, timeout_s: float = 30) -> VieneuEngine:
    model_dir = tmp_path / "model"
    model_dir.mkdir(exist_ok=True)
    return VieneuEngine.load(
        model_dir,
        packages=packages,
        python=PYTHON,
        timeout_s=timeout_s,
        work_dir=tmp_path / "work",
    )


def test_worker_argv_is_isolated(tmp_path):
    engine = _load(tmp_path, _packages(tmp_path))
    try:
        args = list(engine.process.args)
        assert args[:5] == [str(PYTHON), "-I", "-S", "-B", str(WORKER_SCRIPT)]
        assert args[args.index("--packages") + 1] == str(tmp_path / "packages")
        assert args[args.index("--model-dir") + 1] == str(tmp_path / "model")
        assert engine.device == "cpu"
    finally:
        engine.close()


def test_worker_round_trip_and_seed(tmp_path):
    engine = _load(tmp_path, _packages(tmp_path))
    ref = engine.load_reference(_ref_wav(tmp_path), "ignored")
    a = engine.infer_chunk("xin chào", ref, seed=42)
    b = engine.infer_chunk("xin chào", ref, seed=42)
    c = engine.infer_chunk("xin chào", ref, seed=43)
    assert isinstance(a, np.ndarray) and a.dtype == np.float32
    assert np.array_equal(a, b) and len(a) > 0
    assert not np.array_equal(a, c)
    engine.close()
    assert engine.process.poll() == 0
    engine.close()  # idempotent
    assert not (tmp_path / "work").exists() or not any((tmp_path / "work").iterdir())


def test_worker_cannot_see_parent_site_packages(tmp_path):
    assert importlib.util.find_spec("fastapi") is not None  # present in the parent env
    with pytest.raises(RuntimeError, match=r"VieNeu-TTS failed: .*fastapi"):
        _load(tmp_path, _packages(tmp_path, import_fastapi=True))


def test_memory_error_maps_to_out_of_memory(tmp_path):
    packages = _packages(tmp_path, memory_error=True)
    engine = _load(tmp_path, packages)
    try:
        ref = engine.load_reference(_ref_wav(tmp_path), "")
        with pytest.raises(MemoryError) as info:
            engine.infer_chunk("xin chào", ref, seed=1)
        assert is_out_of_memory(info.value)
        assert "fake allocator exhausted" in str(info.value)
        _set_flags(packages)
        assert engine.infer_chunk("xin chào", ref, seed=1).size > 0  # worker survived
    finally:
        engine.close()


def test_library_errors_map_to_runtime_error_and_worker_survives(tmp_path):
    engine = _load(tmp_path, _packages(tmp_path))
    try:
        with pytest.raises(RuntimeError, match="VieNeu-TTS failed: no reference audio"):
            engine.load_reference(tmp_path / "missing.wav", "")
        ref = engine.load_reference(_ref_wav(tmp_path), "")
        assert engine.infer_chunk("xin chào", ref, seed=1).size > 0
    finally:
        engine.close()


def test_library_stdout_does_not_corrupt_protocol(tmp_path):
    engine = _load(tmp_path, _packages(tmp_path, stdout_garbage=True))
    try:
        ref = engine.load_reference(_ref_wav(tmp_path), "")
        for _ in range(3):
            assert engine.infer_chunk("xin chào", ref, seed=7).size > 0
        assert engine.process.poll() is None
    finally:
        engine.close()


def test_worker_death_is_reported_and_next_load_restarts(tmp_path):
    packages = _packages(tmp_path, exit_code=3)
    engine = _load(tmp_path, packages)
    ref = engine.load_reference(_ref_wav(tmp_path), "")
    with pytest.raises(RuntimeError, match="stopped unexpectedly"):
        engine.infer_chunk("xin chào", ref, seed=1)
    assert engine.process.poll() == 3
    with pytest.raises(RuntimeError, match="stopped unexpectedly"):
        engine.infer_chunk("xin chào", ref, seed=1)
    engine.close()

    _set_flags(packages)
    fresh = _load(tmp_path, packages)
    try:
        ref = fresh.load_reference(_ref_wav(tmp_path), "")
        assert fresh.infer_chunk("xin chào", ref, seed=1).size > 0
    finally:
        fresh.close()


def test_request_timeout_kills_worker(tmp_path):
    engine = _load(tmp_path, _packages(tmp_path, sleep_s=5))
    try:
        ref = engine.load_reference(_ref_wav(tmp_path), "")
        engine._timeout_s = 0.2  # Only the inference request has a short deadline, not startup.
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="VieNeu-TTS did not respond"):
            engine.infer_chunk("xin chào", ref, seed=1)
        assert time.monotonic() - started < 4
        assert engine.process.poll() is not None
    finally:
        engine.close()


def test_close_interrupts_an_inflight_request(tmp_path, monkeypatch):
    engine = _load(tmp_path, _packages(tmp_path, sleep_s=30))
    ref = engine.load_reference(_ref_wav(tmp_path), "")
    waiting = threading.Event()
    await_reply = engine._await_reply
    errors = []

    def await_inference():
        waiting.set()
        return await_reply()

    def infer():
        try:
            engine.infer_chunk("Xin chào", ref, seed=1)
        except RuntimeError as exc:
            errors.append(str(exc))

    monkeypatch.setattr(engine, "_await_reply", await_inference)
    monkeypatch.setattr("frameflow.media.tts_local.vieneu_engine.QUIT_WAIT_S", 0.1)
    request = threading.Thread(target=infer, daemon=True)
    request.start()
    try:
        assert waiting.wait(timeout=5)
        started = time.monotonic()
        engine.close()
        request.join(timeout=2)
        assert time.monotonic() - started < 2
        assert not request.is_alive()
        assert errors == ["VieNeu-TTS worker stopped unexpectedly"]
        assert engine.process.poll() is not None
    finally:
        if engine.process.poll() is None:
            engine.process.kill()
        request.join(timeout=2)
        engine.close()


def test_reinstalled_packages_restart_the_worker(tmp_path):
    packages = _packages(tmp_path)
    engine = _load(tmp_path, packages)
    try:
        ref = engine.load_reference(_ref_wav(tmp_path), "")
        before = engine.infer_chunk("xin chào", ref, seed=5)
        old = engine.process
        # Models reinstall: the folder is swapped for a freshly built one.
        packages.rename(tmp_path / "packages-old")
        _packages(tmp_path)
        after = engine.infer_chunk("xin chào", ref, seed=5)
        assert engine.process is not old
        assert old.poll() is not None
        assert np.array_equal(before, after)  # voice re-registered with the new worker
    finally:
        engine.close()


def test_encode_joins_with_gap_and_limits_peak(tmp_path):
    engine = _load(tmp_path, _packages(tmp_path))
    try:
        a = np.full(4800, 2.0, dtype=np.float32)
        b = np.full(2400, -0.5, dtype=np.float32)
        data = engine.encode([a, b])
    finally:
        engine.close()
    with wave.open(io.BytesIO(data), "rb") as w:
        assert w.getframerate() == identity.VIENEU_OUTPUT_RATE == 48000
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    gap = identity.VIENEU_OUTPUT_RATE * identity.VIENEU_GAP_MS // 1000
    assert pcm.size == 4800 + gap + 2400
    assert np.all(pcm[4800 : 4800 + gap] == 0)
    assert np.abs(pcm).max() / 32767 == pytest.approx(identity.PEAK_LIMIT, abs=1e-3)
    with pytest.raises(ValueError):
        engine.encode([])


def test_worker_recipe_matches_identity():
    assert vieneu_worker.VIENEU_TEMPERATURE == identity.VIENEU_TEMPERATURE
    assert vieneu_worker.VIENEU_TOP_K == identity.VIENEU_TOP_K
    assert vieneu_worker.VIENEU_TOP_P == identity.VIENEU_TOP_P


def test_infer_request_seeds_and_uses_recipe(tmp_path):
    class Recorder:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        def infer(self, text: str, **kwargs: Any) -> list[float]:
            import random

            self.calls.append((text, kwargs))
            return [random.random()]

        def save(self, audio: list[float], path: str) -> None:
            Path(path).write_text(json.dumps(audio), encoding="utf-8")

    tts = Recorder()
    out = tmp_path / "o.wav"
    reply = vieneu_worker.handle_request(
        tts, {"op": "infer", "text": "xin chào", "seed": 9, "out": str(out)}
    )
    first = out.read_text(encoding="utf-8")
    vieneu_worker.handle_request(
        tts, {"op": "infer", "text": "xin chào", "seed": 9, "out": str(out)}
    )
    assert reply == {"ok": True}
    assert out.read_text(encoding="utf-8") == first  # seeded before every call
    assert tts.calls[0] == (
        "xin chào",
        {
            "voice": "ref",
            "temperature": identity.VIENEU_TEMPERATURE,
            "top_k": identity.VIENEU_TOP_K,
            "top_p": identity.VIENEU_TOP_P,
        },
    )
    with pytest.raises(ValueError, match="unknown op"):
        vieneu_worker.handle_request(tts, {"op": "nope"})


def test_load_backend_uses_local_files_only(tmp_path, monkeypatch):
    packages = _packages(tmp_path)
    monkeypatch.syspath_prepend(str(packages))
    for name in [m for m in sys.modules if m == "vieneu" or m.startswith("vieneu.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.delenv("HF_HUB_OFFLINE")
    model_dir = tmp_path / "model"
    try:
        tts = vieneu_worker.load_backend(model_dir)
        from vieneu._v3_turbo_engine.onnx_runtime_lite import OnnxV3LiteEngine

        assert tts.hf_offline == "1"
        assert tts.codec_dir == model_dir / "codec"
        assert tts.kwargs == {
            "mode": "v3turbo",
            "backend": "onnx",
            "backbone_repo": str(model_dir),
            "onnx_dir": str(model_dir / "onnx_update"),
        }
        with pytest.raises(RuntimeError, match="only local files"):
            OnnxV3LiteEngine._fetch("pnnbao-ump/VieNeu-TTS-v3-Turbo", [], None)
    finally:
        for name in [m for m in sys.modules if m == "vieneu" or m.startswith("vieneu.")]:
            del sys.modules[name]
