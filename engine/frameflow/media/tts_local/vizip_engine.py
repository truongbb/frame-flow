"""ViZipVoice inference in the app's own Python (recipe v1, ``tts-local`` extra).

Loading reads only the installed model generation: ``config.json``, ``tokens.txt`` and the
fp16 checkpoint (``torch.load(weights_only=True)``, applied to the float32 model on CPU, then
moved), Vocos from the local ``vocos/`` files and the soe-vinorm models from ``vinorm/``.
``HF_HUB_OFFLINE`` is set when unset and every library is handed local paths, so nothing is
downloaded (soe-vinorm would call ``snapshot_download`` without ``model_path``). The vendored
code (``frameflow.media.tts_local.vizip``) reads audio with soundfile, never torchaudio I/O.

Recipe v1 (part of the synthesis identity): ``lhotse.utils.fix_random_seed(seed)`` before
every chunk; per chunk the soe-vinorm normalized text and upstream's
``get_sentence_inference_params`` (1 word: >=24 steps, speed 0.6; 2-4 words: speed 0.8);
``generate_sentence`` with ``VIZIP_NUM_STEP``/``VIZIP_GUIDANCE_SCALE``/``VIZIP_T_SHIFT``/
``VIZIP_TARGET_RMS``/``VIZIP_FEAT_SCALE``; chunks joined with ``VIZIP_GAP_MS`` of silence, edge
fades, peak limited to ``PEAK_LIMIT``, 24 kHz PCM16 output.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from frameflow.jobs.priority import limit_torch_threads
from frameflow.media.local_resources import GIB, probe_system_resources
from frameflow.media.models.catalog import MODEL_CATALOG, VIZIP_MODEL_ID
from frameflow.media.tts_local.engine import limit_mps_memory, pcm16_wav, pick_device
from frameflow.media.tts_local.identity import (
    PEAK_LIMIT,
    VIZIP_FADE_IN_MS,
    VIZIP_FADE_OUT_MS,
    VIZIP_FEAT_SCALE,
    VIZIP_GAP_MS,
    VIZIP_GUIDANCE_SCALE,
    VIZIP_NUM_STEP,
    VIZIP_OUTPUT_RATE,
    VIZIP_T_SHIFT,
    VIZIP_TARGET_RMS,
)
from frameflow.media.tts_local.vizip.text import (
    get_sentence_inference_params,
    normalize_vietnamese_text,
)

WEIGHTS = "checkpoint-1860000.pt"
CONFIG = "config.json"
TOKENS = "tokens.txt"
VOCOS_DIR = "vocos"
VINORM_DIR = "vinorm"


def _validate_sample_rate(sampling_rate: int) -> None:
    if sampling_rate != VIZIP_OUTPUT_RATE:
        raise ValueError(
            f"ViZipVoice model samples at {sampling_rate} Hz, expected {VIZIP_OUTPUT_RATE}"
        )


def vinorm_files() -> tuple[str, ...]:
    """The soe-vinorm model files (relative to ``vinorm/``) pinned in the catalog."""
    spec = next(s for s in MODEL_CATALOG if s.model_id == VIZIP_MODEL_ID)
    prefix = f"{VINORM_DIR}/"
    return tuple(
        f.rel_path.removeprefix(prefix) for f in spec.files if f.rel_path.startswith(prefix)
    )


def load_vinorm_normalizer(vinorm_dir: Path) -> Callable[[str], str]:
    """One ``SoeNormalizer`` over the installed model files; never the hub cache.

    A missing file raises here: soe-vinorm itself only downloads when ``model_path`` is None,
    which this never passes, but failing early names the file instead of a pickle error.
    """
    for rel in vinorm_files():
        if not (vinorm_dir / rel).is_file():
            raise FileNotFoundError(f"ViZipVoice text normalizer file missing: {vinorm_dir / rel}")
    from soe_vinorm import SoeNormalizer  # type: ignore[import-not-found]

    normalizer: Any = SoeNormalizer(model_path=str(vinorm_dir))
    normalize: Callable[[str], str] = normalizer.normalize
    return normalize


@dataclass(frozen=True)
class _Reference:
    wav: Any  # torch.Tensor (C, T) at VIZIP_OUTPUT_RATE
    text: str  # normalized transcript


class ViZipEngine:
    """One loaded ViZipVoice model + vocoder + normalizer; owned by the HeavyModelLease."""

    def __init__(
        self,
        *,
        model: Any,
        vocoder: Any,
        tokenizer: Any,
        feature_extractor: Any,
        normalizer: Callable[[str], str],
        device: str,
        torch: Any,
        generate: Callable[..., Any],
        load_prompt: Callable[[str, int], Any],
        seed_everything: Callable[[int], object],
        sampling_rate: int = VIZIP_OUTPUT_RATE,
    ) -> None:
        _validate_sample_rate(sampling_rate)
        self._model: Any = model
        self._vocoder: Any = vocoder
        self._tokenizer: Any = tokenizer
        self._feature_extractor: Any = feature_extractor
        self._normalizer: Callable[[str], str] | None = normalizer
        self.device = device
        self._torch = torch
        self._generate = generate
        self._load_prompt = load_prompt
        self._seed_everything = seed_everything

    @classmethod
    def load(cls, model_dir: Path, *, device: str | None = None) -> ViZipEngine:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        config = json.loads((model_dir / CONFIG).read_text(encoding="utf-8"))
        sampling_rate = int(config["feature"]["sampling_rate"])
        _validate_sample_rate(sampling_rate)
        import torch  # type: ignore[import-not-found]
        from lhotse.utils import fix_random_seed  # type: ignore[import-not-found]

        from frameflow.media.tts_local.vizip.feature import VocosFbank
        from frameflow.media.tts_local.vizip.infer import (
            generate_sentence,
            get_vocoder,
            load_prompt_wav,
        )
        from frameflow.media.tts_local.vizip.tokenizer import SimpleTokenizer

        limit_torch_threads(torch)
        from frameflow.media.tts_local.vizip.zipvoice import ZipVoice

        available = probe_system_resources(model_dir).available_memory_bytes
        # Small-headroom runs use CPU instead of allocating shared Metal memory (as F5).
        resolved = device or ("cpu" if available < 4 * GIB else pick_device(torch))
        if resolved == "mps":
            limit_mps_memory(torch, probe_system_resources(model_dir).available_memory_bytes)
        normalizer = load_vinorm_normalizer(model_dir / VINORM_DIR)
        tokenizer = SimpleTokenizer(str(model_dir / TOKENS))
        model = ZipVoice(
            **config["model"], vocab_size=tokenizer.vocab_size, pad_id=tokenizer.pad_id
        )
        # The checkpoint pickle holds only {"model": OrderedDict of fp16 tensors}. Apply it to
        # the float32 model on CPU and drop it before moving the model to the device.
        checkpoint = torch.load(str(model_dir / WEIGHTS), map_location="cpu", weights_only=True)
        state = checkpoint["model"]
        if not isinstance(state, dict) or not state:
            raise ValueError("ViZipVoice checkpoint contains no model weights")
        if next(iter(state)).startswith("module."):
            state = {key.removeprefix("module."): value for key, value in state.items()}
        model.load_state_dict(state, strict=True)
        del state, checkpoint
        model = model.to(resolved).eval()
        vocoder = get_vocoder(str(model_dir / VOCOS_DIR)).to(resolved).eval()
        return cls(
            model=model,
            vocoder=vocoder,
            tokenizer=tokenizer,
            feature_extractor=VocosFbank(),
            normalizer=normalizer,
            device=resolved,
            torch=torch,
            generate=generate_sentence,
            load_prompt=load_prompt_wav,
            seed_everything=fix_random_seed,
            sampling_rate=sampling_rate,
        )

    def _normalize(self, text: str) -> str:
        if self._normalizer is None:
            raise RuntimeError("ViZipVoice engine is closed")
        return normalize_vietnamese_text(text, self._normalizer)

    def load_reference(self, path: Path, transcript: str) -> object:
        return _Reference(
            wav=self._load_prompt(str(path), VIZIP_OUTPUT_RATE),
            text=self._normalize(transcript),
        )

    def infer_chunk(self, text: str, reference: object, *, speed: float, seed: int) -> object:
        import numpy as np

        if not isinstance(reference, _Reference):
            raise TypeError("reference must come from ViZipEngine.load_reference")
        sentence = self._normalize(text)
        if not sentence:
            raise ValueError("ViZipVoice got no text to synthesize")
        num_step, sentence_speed, _ = get_sentence_inference_params(
            sentence, VIZIP_NUM_STEP, float(speed)
        )
        self._seed_everything(int(seed))
        with self._torch.inference_mode():
            wav = self._generate(
                prompt_text=reference.text,
                prompt_wav=reference.wav,
                text=sentence,
                model=self._model,
                vocoder=self._vocoder,
                tokenizer=self._tokenizer,
                feature_extractor=self._feature_extractor,
                device=self.device,
                num_step=num_step,
                guidance_scale=VIZIP_GUIDANCE_SCALE,
                speed=sentence_speed,
                t_shift=VIZIP_T_SHIFT,
                target_rms=VIZIP_TARGET_RMS,
                feat_scale=VIZIP_FEAT_SCALE,
                sampling_rate=VIZIP_OUTPUT_RATE,
            )
        if hasattr(wav, "cpu"):
            wav = wav.cpu().numpy()
        samples = np.asarray(wav, dtype=np.float32).reshape(-1)
        if samples.size == 0 or not np.isfinite(samples).all():
            raise ValueError("ViZipVoice returned unusable audio")
        return samples

    def encode(self, parts: list[object]) -> bytes:
        import numpy as np

        if not parts:
            raise ValueError("ViZipVoice produced no audio to encode")
        gap = np.zeros(VIZIP_OUTPUT_RATE * VIZIP_GAP_MS // 1000, dtype=np.float32)
        pieces: list[Any] = []
        for index, part in enumerate(parts):
            if index:
                pieces.append(gap)
            pieces.append(np.asarray(part, dtype=np.float32).reshape(-1))
        samples = np.concatenate(pieces)
        fade_in = min(VIZIP_OUTPUT_RATE * VIZIP_FADE_IN_MS // 1000, samples.size)
        fade_out = min(VIZIP_OUTPUT_RATE * VIZIP_FADE_OUT_MS // 1000, samples.size)
        if fade_in > 0:
            samples[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)
        if fade_out > 0:
            samples[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)
        peak = float(np.abs(samples).max()) if samples.size else 0.0
        if peak > 0:
            samples = samples * min(1.0, PEAK_LIMIT / peak)
        return pcm16_wav(samples, VIZIP_OUTPUT_RATE)

    def close(self) -> None:
        self._model = None
        self._vocoder = None
        self._normalizer = None
