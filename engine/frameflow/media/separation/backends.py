"""Separation backend protocol and the torchaudio HDemucs adapter.

Phase 0 observed torchaudio HDEMUCS_HIGH_MUSDB_PLUS on CPU for one 30-second sample;
the production model file and pins are not yet in the catalog.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from frameflow.jobs.handlers import CancelToken
from frameflow.media.extraction.backends import DevicePreference, UsedModel
from frameflow.media.models.catalog import ModelSpec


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

        self._torch = torch
        # Architecture only: the pipeline bundle's get_model() would fetch pretrained
        # weights through Torch Hub. Weights come solely from the pinned local file.
        model = hdemucs_high(sources=list(self.SOURCES))
        weights = model_dir / spec.files[0].rel_path
        state = torch.load(str(weights), map_location="cpu", weights_only=True)
        model.load_state_dict(state)
        resolved = "cuda" if device in ("auto", "cuda") and torch.cuda.is_available() else "cpu"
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
        audio, rate = torchaudio.load(str(wav))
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
        torchaudio.save(str(result.vocals), vocals, target)
        torchaudio.save(str(result.background), background, target)
        return result


def create_torchaudio_hdemucs(
    spec: ModelSpec, model_dir: Path, device: DevicePreference
) -> TorchaudioHDemucsBackend:
    return TorchaudioHDemucsBackend(spec, model_dir, device)
