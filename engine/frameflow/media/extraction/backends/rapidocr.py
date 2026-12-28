"""RapidOCR (Paddle-derived models on ONNX Runtime) adapter.

Observed working in Phase 0 (rapidocr-onnxruntime 1.4.4, CPU) on one sample; production
model files and pins are not yet in the catalog. Explicit local model paths only.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Any, cast

from frameflow.domain.types import NormalizedRect
from frameflow.media.compute import choose_accelerator
from frameflow.media.extraction.backends import DevicePreference, OcrResult, UsedModel
from frameflow.media.models.catalog import ModelSpec

if TYPE_CHECKING:
    import numpy as np


@dataclass(frozen=True)
class _TextBox:
    left: float
    right: float
    top: float
    bottom: float
    text: str
    confidence: float

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def height(self) -> float:
        return max(1.0, self.bottom - self.top)


@dataclass
class _TextRow:
    anchor: _TextBox
    boxes: list[_TextBox] = field(default_factory=list)

    def accepts(self, box: _TextBox) -> bool:
        # Keep the row anchor fixed: otherwise successive small offsets can
        # bridge two genuinely separate subtitle lines.
        height = min(self.anchor.height, box.height)
        overlap = min(self.anchor.bottom, box.bottom) - max(self.anchor.top, box.top)
        return overlap >= height * 0.5 and abs(self.anchor.center_y - box.center_y) <= height * 0.5


def _reading_rows(boxes: list[_TextBox]) -> list[_TextRow]:
    rows: list[_TextRow] = []
    for box in sorted(boxes, key=lambda b: (b.center_y, b.left)):
        matches = [row for row in rows if row.accepts(box)]
        if matches:
            min(matches, key=lambda row: abs(row.anchor.center_y - box.center_y)).boxes.append(box)
        else:
            rows.append(_TextRow(box, [box]))
    return rows


class RapidOcrBackend:
    def __init__(self, spec: ModelSpec, model_dir: Path, device: DevicePreference = "auto") -> None:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        import onnxruntime  # type: ignore[import-not-found]
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]

        files = {Path(f.rel_path).stem: model_dir / f.rel_path for f in spec.files}
        providers = set(onnxruntime.get_available_providers())
        requested: str = device
        if requested == "auto":
            requested = "cuda" if "CUDAExecutionProvider" in providers else (
                "dml" if sys.platform == "win32" and "DmlExecutionProvider" in providers else "cpu"
            )
        if requested == "cuda" and "CUDAExecutionProvider" not in providers:
            requested = "cpu"
        if requested == "dml" and "DmlExecutionProvider" not in providers:
            requested = "cpu"
        selected: str = str(choose_accelerator(cast(DevicePreference, requested)))
        flags = {
            "det_use_cuda": selected == "cuda", "cls_use_cuda": selected == "cuda", "rec_use_cuda": selected == "cuda",
            "det_use_dml": selected == "dml", "cls_use_dml": selected == "dml", "rec_use_dml": selected == "dml",
        }
        self._engine = RapidOCR(
            det_model_path=str(files["det"]),
            rec_model_path=str(files["rec"]),
            cls_model_path=str(files["cls"]) if "cls" in files else None,
            **flags,
        )
        actual = "cpu"
        infer = getattr(getattr(self._engine, "text_det", None), "infer", None)
        if getattr(infer, "use_cuda", False):
            actual = "cuda"
        elif getattr(infer, "use_directml", False):
            actual = "dml"
        self.used = UsedModel("ocr", spec.backend, spec.model_id, spec.version, actual)

    def _boxes(self, image: np.ndarray) -> list[_TextBox]:
        result, _ = self._engine(image)
        if not result:
            return []
        return [
            _TextBox(
                min(float(point[0]) for point in line[0]),
                max(float(point[0]) for point in line[0]),
                min(float(point[1]) for point in line[0]),
                max(float(point[1]) for point in line[0]),
                str(line[1]).strip(),
                float(line[2]),
            )
            for line in result
            if str(line[1]).strip()
        ]

    def recognize(self, image: np.ndarray) -> OcrResult:
        return self._result(self._boxes(image))

    @staticmethod
    def _result(boxes: list[_TextBox]) -> OcrResult:
        if not boxes:
            return OcrResult("", None)
        texts = [
            " ".join(box.text for box in sorted(row.boxes, key=lambda box: box.left))
            for row in _reading_rows(boxes)
        ]
        return OcrResult("\n".join(texts), sum(box.confidence for box in boxes) / len(boxes))

    def _subtitle_bands(self, image: np.ndarray) -> list[list[_TextBox]]:
        """Find every spatially distinct text band in one frame."""
        boxes = [box for box in self._boxes(image) if box.confidence >= 0.5]
        rows = _reading_rows(boxes)
        bands: list[list[_TextBox]] = []
        groups: list[list[_TextBox]] = []
        for row in rows:
            # Distant boxes on the same baseline may be separate overlays.
            for box in sorted(row.boxes, key=lambda b: b.left):
                if groups and groups[-1] and groups[-1][0] in row.boxes:
                    previous_box = groups[-1][-1]
                    if box.left - previous_box.right <= max(box.height, previous_box.height) * 2:
                        groups[-1].append(box)
                        continue
                groups.append([box])
        for group in groups:
            if bands:
                previous = bands[-1]
                gap = min(b.top for b in group) - max(b.bottom for b in previous)
                overlap = min(max(b.right for b in group), max(b.right for b in previous)) - max(
                    min(b.left for b in group), min(b.left for b in previous)
                )
                small, large = sorted((
                    median(b.height for b in group), median(b.height for b in previous)
                ))
                # A tall printed character on a nearby object must not bridge a
                # large gap into the subtitle. Adjacent bilingual caption rows
                # have comparable glyph heights and much tighter line spacing.
                if gap <= small * 0.9 and large <= small * 1.8 and overlap > 0:
                    previous.extend(group)
                    continue
            bands.append(list(group))
        return bands

    def recognize_all_subtitles(self, image: np.ndarray, region: NormalizedRect) -> list[Any]:
        """Return all OCR bands as unconfirmed caption candidates."""
        from frameflow.media.extraction.caption_tracks import CaptionBand
        from frameflow.media.extraction.ocr import clean_ocr_text

        height, width = (int(size) for size in image.shape[:2])
        output = []
        for band in self._subtitle_bands(image):
            result = self._result(band)
            left = max(0.0, min(b.left for b in band) - 4) / width
            top = max(0.0, min(b.top for b in band) - 4) / height
            right = min(float(width), max(b.right for b in band) + 4) / width
            bottom = min(float(height), max(b.bottom for b in band) + 4) / height
            if right <= left or bottom <= top:
                continue
            output.append(CaptionBand(
                text=clean_ocr_text(result.text), confidence=result.confidence,
                rect=NormalizedRect(x=left, y=top, width=right-left, height=bottom-top),
                glyph_height=median(b.height for b in band) / height,
            ))
        return output

    def recognize_subtitles(self, image: np.ndarray, region: NormalizedRect) -> OcrResult:
        """Compatibility API: choose the best single band using the setup hint."""
        self.last_subtitle_bounds: NormalizedRect | None = None
        bands = self.recognize_all_subtitles(image, region)
        return self.select_subtitle_band(bands, region)

    def select_subtitle_band(self, bands: list[Any], region: NormalizedRect) -> OcrResult:
        """Select a legacy result from an already recognized set of bands."""
        self.last_subtitle_bounds = None
        if not bands:
            return OcrResult("", None)

        def score(band: Any) -> float:
            left, right = band.rect.x, band.rect.x + band.rect.width
            y = band.rect.y + band.rect.height / 2
            center = (left + right) / 2
            coverage = min(1.0, (right - left) / 0.6)
            return float(
                
                coverage * 2 + (1 - abs(center - 0.5) * 2)
                + (0.6 if y >= 0.4 else 0)
                - abs(y - (region.y + region.height / 2)) * 0.5
                + (band.confidence or 0) * 0.2
                
            )

        chosen = max(bands, key=score)
        if score(chosen) < 2:
            return OcrResult("", None)
        self.last_subtitle_bounds = chosen.rect
        return OcrResult(chosen.text, chosen.confidence)


def create_rapidocr(spec: ModelSpec, model_dir: Path, device: DevicePreference) -> RapidOcrBackend:
    return RapidOcrBackend(spec, model_dir, device)
