"""Separation backend protocol and the torchaudio HDemucs adapter.

Phase 0 observed torchaudio HDEMUCS_HIGH_MUSDB_PLUS on CPU for one 30-second sample;
the production model file and pins are not yet in the catalog.
"""

from __future__ import annotations

import os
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


class TorchaudioHDemucsBackend:  # pragma: no cover - needs the optional separation extra
    CHUNK_S = 10.0

    def __init__(self, spec: ModelSpec, model_dir: Path, device: DevicePreference) -> None:
        os.environ["HF_HUB_OFFLINE"] = "1"
        import torch  # type: ignore[import-not-found]
        from torchaudio.pipelines import HDEMUCS_HIGH_MUSDB_PLUS  # type: ignore[import-not-found]

        self._torch = torch
        self._bundle = HDEMUCS_HIGH_MUSDB_PLUS
        model = self._bundle.get_model()  # architecture only; weights come from model_dir
        weights = model_dir / spec.files[0].rel_path
        model.load_state_dict(torch.load(str(weights), map_location="cpu"))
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
        target = self._bundle.sample_rate
        if rate != target:
            audio = torchaudio.functional.resample(audio, rate, target)
        chunk = int(self.CHUNK_S * target)
        sources = list(self._model.sources)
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
