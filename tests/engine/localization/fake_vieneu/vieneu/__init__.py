"""Fake ``vieneu`` package for the worker tests (stdlib only, no model).

Behaviour flags come from ``flags.json`` next to this package (the packages dir), read on
every call: ``import_fastapi`` (import a parent-env library at load), ``stdout_garbage``
(print junk to stdout and fd 1), ``memory_error``, ``sleep_s``, ``exit_code`` (``os._exit``)
on infer.
"""

from __future__ import annotations

import json
import os
import random
import time
import wave
from pathlib import Path

from vieneu._v3_turbo_engine.onnx_runtime_lite import OnnxV3LiteEngine

CODEC_REPO = "OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX"
RATE = 48000
FLAGS = Path(__file__).resolve().parent.parent / "flags.json"


def _flags() -> dict:
    try:
        return json.loads(FLAGS.read_text(encoding="utf-8"))
    except OSError:
        return {}


def _garbage(where: str) -> None:
    print(f"garbage from {where} {{not json")
    os.write(1, f"raw fd-1 junk from {where}\n".encode())


class _Tts:
    def __init__(self, **kwargs) -> None:
        flags = _flags()
        if flags.get("import_fastapi"):
            import fastapi  # noqa: F401  (must not be importable in the isolated worker)
        if flags.get("stdout_garbage"):
            _garbage("load")
        self.kwargs = kwargs
        self.hf_offline = os.environ.get("HF_HUB_OFFLINE")
        # Like vieneu 3.9.0: the codec location comes only from the fetcher.
        self.codec_dir = OnnxV3LiteEngine._fetch(CODEC_REPO, ["encode.onnx"], None)
        self.voices: dict[str, str] = {}
        self.calls: list[dict] = []

    def add_voice(self, name: str, path: str) -> None:
        if not Path(path).is_file():
            raise FileNotFoundError(f"no reference audio at {path}")
        self.voices[name] = path

    def infer(self, text: str, voice=None, temperature=None, top_k=None, top_p=None):
        flags = _flags()
        if flags.get("stdout_garbage"):
            _garbage("infer")
        if flags.get("memory_error"):
            raise MemoryError("fake allocator exhausted")
        if flags.get("sleep_s"):
            time.sleep(float(flags["sleep_s"]))
        if flags.get("exit_code"):
            os._exit(int(flags["exit_code"]))
        if voice not in self.voices:
            raise ValueError(f"unknown voice {voice!r}")
        self.calls.append(
            {"text": text, "temperature": temperature, "top_k": top_k, "top_p": top_p}
        )
        return [random.uniform(-0.5, 0.5) for _ in range(RATE // 10 + len(text))]

    def save(self, audio, path: str) -> None:
        frames = b"".join(
            int(max(-1.0, min(1.0, x)) * 32767).to_bytes(2, "little", signed=True) for x in audio
        )
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(frames)


def Vieneu(**kwargs):
    return _Tts(**kwargs)
