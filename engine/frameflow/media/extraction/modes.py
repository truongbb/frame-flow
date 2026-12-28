"""Shared types for the extraction modes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from frameflow.domain.render import MaskKeyframe
from frameflow.domain.types import NormalizedRect
from frameflow.errors import ErrorCode
from frameflow.jobs.handlers import CancelToken
from frameflow.media.audio import RunFn
from frameflow.media.extraction.backends import AsrBackend, OcrBackend, UsedModel
from frameflow.media.extraction.cues import Cue
from frameflow.media.extraction.inputs import ExtractJobInput
from frameflow.media.probe import MediaProbe


@dataclass(frozen=True)
class ModeEnv:
    ffmpeg: Path
    run: RunFn
    source_path: Path
    probe: MediaProbe
    work_dir: Path
    input: ExtractJobInput
    cancel: CancelToken
    progress: Callable[[float, str], None]
    ocr: OcrBackend | None = None
    asr: AsrBackend | None = None
    asr_input_path: Path | None = None
    asr_input: Literal["source", "vocals"] | None = None


@dataclass(frozen=True)
class HybridCandidate:
    asr_text: str
    ocr_text: str | None
    ocr_confidence: float | None
    ocr_start_ms: int | None
    ocr_end_ms: int | None
    agrees: bool | None


@dataclass(frozen=True)
class ModeOutcome:
    status: Literal["complete", "no_content", "unsupported"]
    cues: tuple[Cue, ...]
    error_code: ErrorCode | None = None
    warnings: tuple[str, ...] = ()
    models: tuple[UsedModel, ...] = ()
    asr_input: str | None = None
    candidates: tuple[HybridCandidate, ...] | None = None
    unmatched_ocr: tuple[Cue, ...] = ()
    subtitle_bounds: NormalizedRect | None = None
    subtitle_keyframes: tuple[MaskKeyframe, ...] = ()
    # OCR proposals for additional caption regions.  These are deliberately
    # separate from subtitle_keyframes: they require AI confirmation before a
    # region or cover mask is created.
    caption_tracks: tuple[dict[str, object], ...] = ()
