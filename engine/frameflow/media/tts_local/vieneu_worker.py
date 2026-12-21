"""VieNeu-TTS worker: runs in its own interpreter against the isolated package folder.

Started by ``VieneuEngine`` as ``python -I -S -B vieneu_worker.py --packages DIR --model-dir DIR``
so it sees neither the app's ``runtime-packages`` nor any site-packages: only the standard
library and ``DIR`` (VieNeu and its locked dependencies). This file therefore imports nothing
outside the standard library and nothing from ``frameflow``.

Protocol: one JSON object per line. Requests arrive on stdin; replies go to the original
stdout file descriptor, which is claimed before VieNeu is imported. File descriptor 1 and
``sys.stdout`` are then pointed at stderr, so anything the library prints (Python or native)
can never corrupt the protocol. Audio crosses the boundary only as WAV files.

- startup -> ``{"ok": true, "ready": true}``, or ``{"ok": false, "error", "type"}`` and exit 1
- ``{"op": "voice", "path": wav}`` -> ``{"ok": true, "voice": "ref"}``
- ``{"op": "infer", "text", "seed", "out": wav}`` -> ``{"ok": true}``
- ``{"op": "quit"}`` -> exit 0
- any failure -> ``{"ok": false, "error": str, "type": name}``; the worker keeps serving.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import random
import sys
from pathlib import Path
from typing import Any, TextIO

# Sampling recipe; must equal frameflow.media.tts_local.identity (asserted by the tests).
VIENEU_TEMPERATURE = 0.8
VIENEU_TOP_K = 25
VIENEU_TOP_P = 0.95

VOICE_NAME = "ref"
CODEC_REPO = "OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX"
CODEC_SUBDIR = "codec"
ONNX_SUBDIR = "onnx_update"


def load_backend(model_dir: Path) -> Any:
    """Build the VieNeu v3-turbo ONNX engine from local files only.

    vieneu 3.9.0 does not forward ``codec_dir`` from ``Vieneu(...)`` to the ONNX engine, so the
    engine's artifact fetcher is replaced: the codec repo resolves to ``model_dir/codec`` and any
    other repo is refused (nothing may be downloaded).
    """
    os.environ["HF_HUB_OFFLINE"] = "1"
    from vieneu._v3_turbo_engine import onnx_runtime_lite  # type: ignore[import-not-found]

    codec_dir = model_dir / CODEC_SUBDIR

    def _fetch(repo: str, files: Any = None, subfolder: Any = None) -> Path:
        if repo == CODEC_REPO:
            return codec_dir
        raise RuntimeError(f"VieNeu-TTS tried to fetch {repo!r}; only local files are allowed")

    onnx_runtime_lite.OnnxV3LiteEngine._fetch = staticmethod(_fetch)
    from vieneu import Vieneu  # type: ignore[import-not-found]

    return Vieneu(
        mode="v3turbo",
        backend="onnx",
        backbone_repo=str(model_dir),
        onnx_dir=str(model_dir / ONNX_SUBDIR),
    )


def seed_everything(seed: int) -> None:
    random.seed(seed)
    try:
        import numpy
    except ImportError:
        return
    numpy.random.seed(seed % (2**32))


def handle_request(tts: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Serve one non-quit request; raises on failure (the caller turns it into a reply)."""
    op = request.get("op")
    if op == "voice":
        tts.add_voice(VOICE_NAME, str(request["path"]))
        return {"ok": True, "voice": VOICE_NAME}
    if op == "infer":
        seed_everything(int(request["seed"]))
        audio = tts.infer(
            str(request["text"]),
            voice=VOICE_NAME,
            temperature=VIENEU_TEMPERATURE,
            top_k=VIENEU_TOP_K,
            top_p=VIENEU_TOP_P,
        )
        tts.save(audio, str(request["out"]))
        return {"ok": True}
    raise ValueError(f"unknown op {op!r}")


def _error(exc: BaseException) -> dict[str, Any]:
    return {"ok": False, "error": str(exc) or type(exc).__name__, "type": type(exc).__name__}


def _send(proto: TextIO, reply: dict[str, Any]) -> None:
    proto.write(json.dumps(reply) + "\n")
    proto.flush()


def claim_protocol_stream() -> TextIO:
    """Keep the real stdout for replies; send fd 1 and ``sys.stdout`` to stderr."""
    sys.stdout.flush()
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return proto


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VieNeu-TTS worker")
    parser.add_argument("--packages", required=True, type=Path)
    parser.add_argument("--model-dir", required=True, type=Path)
    args = parser.parse_args(argv)

    proto = claim_protocol_stream()
    sys.path.insert(0, str(args.packages))
    try:
        tts = load_backend(args.model_dir)
    except Exception as exc:  # noqa: BLE001 - any library failure is reported to the client
        _send(proto, _error(exc))
        return 1
    _send(proto, {"ok": True, "ready": True})

    requests = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
    for line in requests:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise TypeError("request must be a JSON object")
            if request.get("op") == "quit":
                return 0
            reply = handle_request(tts, request)
        except Exception as exc:  # noqa: BLE001 - the worker survives ordinary errors
            reply = _error(exc)
        _send(proto, reply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
