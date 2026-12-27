"""F5-TTS Vietnamese inference in the app's own Python (recipe v1, ``tts-local`` extra).

Loading: weights with ``torch.load(weights_only=True)`` from the installed model generation
(EMA weights of ``model_last.pt``), vocabulary ``vocab.txt``, Vocos from the local ``vocos/``
files, with Hugging Face offline. Nothing is downloaded and no upstream preprocessing runs: the
reference audio was normalized at upload (24 kHz mono, 3-15 s, untrimmed) and is read with
soundfile (``torchaudio.load`` needs TorchCodec, which the runtime does not ship); the
reference and target text use NFC lowercase, matching Vietnamese training/inference.
The displayed transcript and subtitle text are preserved.

Recipe v2 (part of the synthesis identity): float32, nfe_step 32, cfg_strength 2.0,
sway_sampling_coef -1, the speed option (default 0.65), ``torch.manual_seed(42)`` before every
chunk, chunks synthesized sequentially, peak limited to 0.95, 24 kHz PCM16 output.
"""

from __future__ import annotations

import io
import os
import unicodedata
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from frameflow.errors import TtsLocalOom
from frameflow.jobs.priority import limit_torch_threads
from frameflow.media.local_resources import GIB, probe_system_resources
from frameflow.media.tts_local.identity import (
    CFG_STRENGTH,
    NFE_STEP,
    OUTPUT_RATE,
    PEAK_LIMIT,
    SEED,
    SWAY_SAMPLING_COEF,
)

WEIGHTS = "model_last.pt"
VOCAB = "vocab.txt"
VOCOS_DIR = "vocos"


class LocalTtsEngine(Protocol):
    device: str

    def load_reference(self, path: Path, transcript: str) -> object: ...

    # ``infer_chunk(text, reference, **options)``: each engine names its own keyword-only
    # options (F5 ``speed``; ViZipVoice ``speed``/``seed``; VieNeu ``seed``), so the member is
    # typed as a read-only callable rather than one fixed signature.
    @property
    def infer_chunk(self) -> Callable[..., object]: ...

    def encode(self, parts: list[object]) -> bytes: ...


def is_out_of_memory(exc: BaseException) -> bool:
    name = type(exc).__name__
    return (
        isinstance(exc, MemoryError)
        or name == "OutOfMemoryError"
        or "out of memory" in str(exc).lower()
    )


def limit_mps_memory(torch: Any, available_memory_bytes: int) -> float:
    """Keep Metal allocations below half its recommended working set and reserve 2 GiB.

    The allocator raises an ordinary OOM when this limit is reached. Zero (unlimited)
    and ratios above Metal's recommendation are deliberately never used.
    """
    recommended = int(torch.mps.recommended_max_memory())
    budget = available_memory_bytes - 2 * GIB
    if recommended <= 0 or budget <= 0:
        raise TtsLocalOom("Local voice paused: not enough system memory for the Metal device.")
    fraction = min(0.5, budget / recommended)
    torch.mps.set_per_process_memory_fraction(float(fraction))
    return fraction


def pick_device(torch: Any) -> str:
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def pcm16_wav(samples: Any, rate: int = OUTPUT_RATE) -> bytes:
    """Encode float samples in [-1, 1] (a NumPy array) as mono PCM16 WAV."""
    import numpy as np

    data = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    pcm = np.round(data * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


class F5Engine:
    """One loaded F5 model + vocoder; owned by the HeavyModelLease, used sequentially."""

    def __init__(self, model: Any, vocoder: Any, device: str, torch: Any, infer: Any) -> None:
        self._model = model
        self._vocoder = vocoder
        self.device = device
        self._torch = torch
        self._infer = infer

    @classmethod
    def load(cls, model_dir: Path, *, device: str | None = None) -> F5Engine:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        from importlib.resources import files

        import torch  # type: ignore[import-not-found]
        from f5_tts.infer import utils_infer  # type: ignore[import-not-found]
        from f5_tts.model import CFM, DiT  # type: ignore[import-not-found]
        from f5_tts.model.utils import get_tokenizer  # type: ignore[import-not-found]
        from omegaconf import OmegaConf  # type: ignore[import-not-found]

        limit_torch_threads(torch)
        available = probe_system_resources(model_dir).available_memory_bytes
        # Small-headroom runs use CPU instead of allocating shared Metal memory.
        resolved = device or ("cpu" if available < 4 * GIB else pick_device(torch))
        if resolved == "mps":
            limit_mps_memory(torch, probe_system_resources(model_dir).available_memory_bytes)
        cfg = OmegaConf.load(str(files("f5_tts").joinpath("configs/F5TTS_Base.yaml")))
        vocab_char_map, vocab_size = get_tokenizer(str(model_dir / VOCAB), "custom")
        model = CFM(
            transformer=DiT(
                **cfg.model.arch,
                text_num_embeds=vocab_size,
                mel_dim=utils_infer.n_mel_channels,
            ),
            mel_spec_kwargs={
                "n_fft": utils_infer.n_fft,
                "hop_length": utils_infer.hop_length,
                "win_length": utils_infer.win_length,
                "n_mel_channels": utils_infer.n_mel_channels,
                "target_sample_rate": utils_infer.target_sample_rate,
                "mel_spec_type": "vocos",
            },
            odeint_kwargs={"method": utils_infer.ode_method},
            vocab_char_map=vocab_char_map,
        )
        # Read and apply EMA weights on CPU first. Loading the checkpoint directly on
        # Metal keeps both its tensors and the destination model in the MPS allocator,
        # which can exceed the device budget even when system admission has passed.
        # The helper drops checkpoint tensors before returning; only then move the model.
        if resolved == "cpu" and available < 4 * GIB:
            # Memory-map checkpoint storage so file-backed pages can be reclaimed
            # instead of retaining an extra anonymous copy while assigning weights.
            checkpoint = torch.load(str(model_dir / WEIGHTS), map_location="cpu", weights_only=True, mmap=True)
            state = {
                key.removeprefix("ema_model."): value
                for key, value in checkpoint["ema_model_state_dict"].items()
                if key not in ("initted", "step")
            }
            for key in ("mel_spec.mel_stft.mel_scale.fb", "mel_spec.mel_stft.spectrogram.window"):
                state.pop(key, None)
            model.load_state_dict(state)
            del state, checkpoint
        else:
            model = utils_infer.load_checkpoint(
                model, str(model_dir / WEIGHTS), "cpu", dtype=torch.float32, use_ema=True
            )
        model = model.to(resolved)
        vocoder = utils_infer.load_vocoder(
            vocoder_name="vocos",
            is_local=True,
            local_path=str(model_dir / VOCOS_DIR),
            device=resolved,
        )
        return cls(model.eval(), vocoder, resolved, torch, utils_infer.infer_batch_process)

    def load_reference(self, path: Path, transcript: str) -> object:
        import soundfile as sf  # type: ignore[import-not-found]

        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
        audio = self._torch.from_numpy(data.T.copy())
        return (audio, int(rate), unicodedata.normalize("NFC", transcript).lower().strip() + " ")

    def infer_chunk(self, text: str, reference: object, *, speed: float) -> object:
        import numpy as np

        loaded: tuple[Any, int, str] = reference  # type: ignore[assignment]
        audio, rate, ref_text = loaded
        self._torch.manual_seed(SEED)
        with self._torch.inference_mode():
            wav, out_rate, _ = next(
                self._infer(
                    (audio, rate),
                    ref_text,
                    [unicodedata.normalize("NFC", text).lower().strip()],
                    self._model,
                    self._vocoder,
                    mel_spec_type="vocos",
                    progress=None,
                    cross_fade_duration=0.0,
                    nfe_step=NFE_STEP,
                    cfg_strength=CFG_STRENGTH,
                    sway_sampling_coef=SWAY_SAMPLING_COEF,
                    speed=speed,
                    device=self.device,
                )
            )
        samples = np.asarray(wav, dtype=np.float32).reshape(-1)
        if out_rate != OUTPUT_RATE or samples.size == 0 or not np.isfinite(samples).all():
            raise ValueError("F5 returned unusable audio")
        return samples

    def encode(self, parts: list[object]) -> bytes:
        import numpy as np

        samples = np.concatenate([np.asarray(p, dtype=np.float32) for p in parts])
        peak = float(np.abs(samples).max()) if samples.size else 0.0
        if peak > 0:
            samples = samples * min(1.0, PEAK_LIMIT / peak)
        return pcm16_wav(samples)

    def close(self) -> None:
        self._model = None
        self._vocoder = None
