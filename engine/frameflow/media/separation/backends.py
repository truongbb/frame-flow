"""Separation backend protocol and the torchaudio HDemucs adapter.

Phase 0 observed torchaudio HDEMUCS_HIGH_MUSDB_PLUS on CPU for one 30-second sample;
the production model file and pins are not yet in the catalog.
"""

from __future__ import annotations

import logging
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from frameflow.jobs.handlers import CancelToken
from frameflow.jobs.priority import limit_torch_threads
from frameflow.media.compute import choose_accelerator, torch_cpu_reason
from frameflow.media.extraction.backends import DevicePreference, UsedModel
from frameflow.media.models.catalog import ModelSpec

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    import numpy as np


def read_wav_pcm16(path: Path) -> tuple[np.ndarray, int]:
    """(float32 [channels, frames] in [-1, 1), rate) from a PCM16 WAV.

    Stdlib + NumPy only: torchaudio 2.9+ load/save route through TorchCodec, which the
    runtime does not ship. The engine always extracts pcm_s16le before separation.
    """
    import numpy as np

    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{path.name}: expected 16-bit PCM, got {8 * w.getsampwidth()}-bit")
        channels, rate = w.getnchannels(), w.getframerate()
        frames = w.readframes(w.getnframes())
    samples = np.frombuffer(frames, dtype="<i2").reshape(-1, channels).T
    return (samples.astype(np.float32) / 32768.0), rate


def write_wav_pcm16(path: Path, audio: np.ndarray, rate: int) -> None:
    """Write float audio ([channels, frames] or [frames]) as PCM16, clipping to [-1, 1]."""
    import numpy as np

    data = np.asarray(audio, dtype=np.float32)
    if data.ndim == 1:
        data = data[np.newaxis, :]
    pcm = np.round(np.clip(data, -1.0, 1.0).T * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(data.shape[0])
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.ascontiguousarray(pcm).tobytes())


@dataclass(frozen=True)
class SeparatedStems:
    vocals: Path
    background: Path


class SeparationBackend(Protocol):
    used: UsedModel

    def separate(
        self,
        wav: Path,
        out_dir: Path,
        *,
        cancel: CancelToken,
        progress: Callable[[float], None],
    ) -> SeparatedStems: ...


class TorchaudioHDemucsBackend:
    CHUNK_S = 10.0

    SOURCES = ("drums", "bass", "other", "vocals")
    SAMPLE_RATE = 44100

    def __init__(self, spec: ModelSpec, model_dir: Path, device: DevicePreference) -> None:
        import torch  # type: ignore[import-not-found]
        from torchaudio.models import hdemucs_high  # type: ignore[import-not-found]

        limit_torch_threads(torch)
        self._torch = torch
        # Architecture only: the pipeline bundle's get_model() would fetch pretrained
        # weights through Torch Hub. Weights come solely from the pinned local file.
        model = hdemucs_high(sources=list(self.SOURCES))
        weights = model_dir / spec.files[0].rel_path
        state = torch.load(str(weights), map_location="cpu", weights_only=True)
        model.load_state_dict(state)
        cuda = device in ("auto", "cuda") and torch.cuda.is_available()
        resolved = choose_accelerator("cuda") if cuda else "cpu"
        if resolved == "cuda":
            log.info("Separation: cuda")
        else:
            log.info(
                "Separation: CPU (%s)",
                "CPU requested" if device not in ("auto", "cuda")
                else "GPU busy or low GPU memory" if cuda else torch_cpu_reason(torch),
            )
        self._model = model.to(resolved).eval()
        self._device = resolved
        self.used = UsedModel("separation", spec.backend, spec.model_id, spec.version, resolved)

    def separate(
        self,
        wav: Path,
        out_dir: Path,
        *,
        cancel: CancelToken,
        progress: Callable[[float], None],
    ) -> SeparatedStems:
        import torchaudio  # type: ignore[import-not-found]

        torch = self._torch
        samples, rate = read_wav_pcm16(wav)
        audio = torch.from_numpy(samples)
        if audio.shape[0] == 1:
            audio = audio.repeat(2, 1)
        target = self.SAMPLE_RATE
        if rate != target:
            audio = torchaudio.functional.resample(audio, rate, target)
        chunk = int(self.CHUNK_S * target)
        sources = list(self.SOURCES)
        outputs = []
        total = audio.shape[1]
        with torch.no_grad():
            for start in range(0, total, chunk):
                cancel.raise_if_cancelled()
                piece = audio[:, start : start + chunk].unsqueeze(0).to(self._device)
                outputs.append(self._model(piece).squeeze(0).cpu())
                progress(min(1.0, (start + chunk) / total))
        stems = torch.cat(outputs, dim=-1)
        vocals = stems[sources.index("vocals")]
        background = stems.sum(0) - vocals
        out_dir.mkdir(parents=True, exist_ok=True)
        result = SeparatedStems(out_dir / "vocals.wav", out_dir / "background.wav")
        write_wav_pcm16(result.vocals, vocals.numpy(), target)
        write_wav_pcm16(result.background, background.numpy(), target)
        return result


def create_torchaudio_hdemucs(
    spec: ModelSpec, model_dir: Path, device: DevicePreference
) -> TorchaudioHDemucsBackend:
    return TorchaudioHDemucsBackend(spec, model_dir, device)
