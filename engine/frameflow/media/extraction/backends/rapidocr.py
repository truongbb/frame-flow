"""RapidOCR (Paddle-derived models on ONNX Runtime) adapter.

Observed working in Phase 0 (rapidocr-onnxruntime 1.4.4, CPU) on one sample; production
model files and pins are not yet in the catalog. Explicit local model paths only.
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass, field, replace
from importlib import import_module
from pathlib import Path
from queue import LifoQueue
from statistics import median
from typing import TYPE_CHECKING, Any

from frameflow.domain.types import NormalizedRect
from frameflow.media import gpu_runtime
from frameflow.media.compute import choose_accelerator, job_cpu_threads, release_accelerator
from frameflow.media.extraction.backends import DevicePreference, OcrResult, UsedModel
from frameflow.media.models.catalog import ModelSpec

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger(__name__)

DML_PROVIDER = "DmlExecutionProvider"
CUDA_PROVIDER = "CUDAExecutionProvider"

# Why a GPU provider was ruled out for the rest of this process ({"dml": reason}): a provider
# that failed to start or to run once is not tried again for every video.
_gpu_failed: dict[str, str] = {}


def _requested_device(device: DevicePreference, providers: set[str]) -> tuple[str, str | None]:
    """The device to ask for and, when it is the CPU, why."""
    if device == "cpu":
        return "cpu", "CPU requested"
    if sys.platform == "darwin":
        return "cpu", "macOS: OCR runs on the CPU"
    if reason := gpu_runtime.directml_disabled_reason():
        return "cpu", reason
    if device == "auto" and sys.platform == "win32":
        if "dml" in _gpu_failed:
            return "cpu", _gpu_failed["dml"]
        if DML_PROVIDER in providers:
            return "dml", None
        return "cpu", f"{DML_PROVIDER} not available; onnxruntime is not the DirectML build"
    if device in ("auto", "cuda") and CUDA_PROVIDER in providers and "cuda" not in _gpu_failed:
        return "cuda", None
    return "cpu", "no GPU execution provider in onnxruntime"


def _session_device(infer: object) -> str:
    """The provider ONNX Runtime actually put first."""
    session = getattr(infer, "session", None)
    try:
        first = session.get_providers()[0] if session is not None else None
    except Exception:  # noqa: BLE001 - a fake or closed session: use RapidOCR's own flags
        first = None
    if first is not None:
        return {DML_PROVIDER: "dml", CUDA_PROVIDER: "cuda"}.get(str(first), "cpu")
    if getattr(infer, "use_cuda", False):
        return "cuda"
    return "dml" if getattr(infer, "use_directml", False) else "cpu"


def _gpu_label(device: str) -> str:
    return gpu_runtime.directml_label() if device == "dml" else device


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
    def __init__(
        self, spec: ModelSpec, model_dir: Path, device: DevicePreference = "auto", *, parallel: bool = False
    ) -> None:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        onnxruntime = import_module("onnxruntime")
        self._rapidocr = import_module("rapidocr_onnxruntime").RapidOCR
        self._parallel = parallel
        self._files = {Path(f.rel_path).stem: model_dir / f.rel_path for f in spec.files}
        providers = set(onnxruntime.get_available_providers())
        requested, reason = _requested_device(device, providers)
        selected = choose_accelerator(requested)
        if selected == "cpu" and requested != "cpu":
            reason = "GPU busy or low GPU memory"
        try:
            self._engine = self._build(selected)
        except Exception as exc:
            if selected == "cpu":
                raise
            release_accelerator(selected)
            reason = self._rule_out(selected, f"{_gpu_label(selected)} session failed: {exc}")
            selected = "cpu"
            self._engine = self._build("cpu")
        if selected != "cpu" and self._providers() != {selected}:
            release_accelerator(selected)
            reason = self._rule_out(selected, f"ONNX Runtime put the {selected} session on the CPU")
            self._release_engine(selected)
            selected = "cpu"
            self._engine = self._build(selected)
        if selected == "cpu":
            log.info("OCR: CPU (%s)", reason or "no GPU provider")
        else:
            log.info("OCR: %s", _gpu_label(selected))
        self.used = UsedModel("ocr", spec.backend, spec.model_id, spec.version, selected)

    def _providers(self) -> set[str]:
        return {
            _session_device(infer)
            for name, attr in (("text_det", "infer"), ("text_cls", "infer"), ("text_rec", "session"))
            if (infer := getattr(getattr(self._engine, name, None), attr, None)) is not None
        }

    def _release_engine(self, device: str) -> None:
        """Drop the sessions; DirectML ones are released inside the crash guard."""
        if device == "dml":
            with gpu_runtime.directml_attempt():
                self._engine = None
        else:
            self._engine = None

    @staticmethod
    def _rule_out(device: str, reason: str) -> str:
        from frameflow.logging.redaction import redact

        reason = redact(reason)[:300]
        _gpu_failed.setdefault(device, reason)
        log.warning("OCR: %s ruled out for this session: %s", _gpu_label(device), reason)
        return reason

    def _build(self, device: str) -> Any:
        if device == "dml":
            with gpu_runtime.directml_attempt():
                return self._build_sessions(device)
        return self._build_sessions(device)

    def _build_sessions(self, device: str) -> Any:
        files = self._files
        threads = job_cpu_threads()
        # CPU ONNX sessions can run two independent frames concurrently. GPU sessions keep
        # their existing serialization and fallback guards. Both CPU calls together stay
        # inside the current job's core budget rather than each using the whole allocation.
        self.parallel_workers = min(2, threads) if self._parallel and device == "cpu" else 1
        self._session_kwargs = {
            "det_model_path": str(files["det"]),
            "rec_model_path": str(files["rec"]),
            "cls_model_path": str(files["cls"]) if "cls" in files else None,
            # ONNX Runtime otherwise sizes every session to all cores; parallel OCR jobs then
            # oversubscribe the processor. RapidOCR copies these to the det/cls/rec sessions
            # (with DirectML they still size the CPU fallback for unsupported operators).
            "intra_op_num_threads": max(1, threads // self.parallel_workers),
            "inter_op_num_threads": 1,
            "det_use_cuda": device == "cuda", "cls_use_cuda": device == "cuda", "rec_use_cuda": device == "cuda",
            "det_use_dml": device == "dml", "cls_use_dml": device == "dml", "rec_use_dml": device == "dml",
        }
        engine = self._rapidocr(**self._session_kwargs)
        self._cpu_engines: LifoQueue[Any] | None = None
        if self.parallel_workers > 1:
            # RapidOCR's detector stores a shape-specific preprocess object. Each in-flight
            # frame borrows its own wrapper and sessions. The second wrapper is loaded lazily.
            self._cpu_engines = LifoQueue()
            self._cpu_engines.put(None)
            self._cpu_engines.put(engine)
        return engine

    def _run_engine(self, image: np.ndarray) -> Any:
        device = getattr(getattr(self, "used", None), "device", "cpu")
        if device == "cpu":
            if (engines := getattr(self, "_cpu_engines", None)) is None:
                return self._engine(image)
            engine = engines.get()
            try:
                if engine is None:
                    engine = self._rapidocr(**self._session_kwargs)
                return engine(image)
            finally:
                engines.put(engine)
        if device == "dml":
            # The guard also covers releasing the DirectML sessions (native code) after a failure.
            with gpu_runtime.directml_attempt(recognition=True):
                try:
                    return self._engine(image)
                except Exception as exc:  # noqa: BLE001 - any DirectML failure falls back to the CPU
                    reason = self._rule_out(device, f"{_gpu_label(device)} failed while recognizing: {exc}")
                    self._engine = None
        else:
            try:
                return self._engine(image)
            except Exception as exc:  # noqa: BLE001 - any GPU failure falls back to the CPU
                reason = self._rule_out(device, f"{_gpu_label(device)} failed while recognizing: {exc}")
        self._engine = None  # drop the GPU sessions before the CPU ones load
        release_accelerator(device)
        self._engine = self._build("cpu")
        self.used = replace(self.used, device="cpu")
        log.info("OCR: CPU (%s)", reason)
        return self._engine(image)

    def _boxes(self, image: np.ndarray) -> list[_TextBox]:
        result, _ = self._run_engine(image)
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
        from frameflow.media.extraction.caption_tracks import CaptionBand, CaptionLine
        from frameflow.media.extraction.ocr import clean_ocr_text

        height, width = (int(size) for size in image.shape[:2])

        def place(boxes: list[_TextBox]) -> NormalizedRect | None:
            left = max(0.0, min(b.left for b in boxes) - 4) / width
            top = max(0.0, min(b.top for b in boxes) - 4) / height
            right = min(float(width), max(b.right for b in boxes) + 4) / width
            bottom = min(float(height), max(b.bottom for b in boxes) + 4) / height
            if right <= left or bottom <= top:
                return None
            return NormalizedRect(x=left, y=top, width=right - left, height=bottom - top)

        output = []
        for band in self._subtitle_bands(image):
            result = self._result(band)
            rect = place(band)
            if rect is None:
                continue
            lines = []
            for row in _reading_rows(band):
                row_rect = place(row.boxes)
                if row_rect is not None:
                    lines.append(CaptionLine(
                        text=" ".join(b.text for b in sorted(row.boxes, key=lambda b: b.left)),
                        rect=row_rect,
                        glyph_height=median(b.height for b in row.boxes) / height,
                    ))
            output.append(CaptionBand(
                text=clean_ocr_text(result.text), confidence=result.confidence,
                rect=rect,
                glyph_height=median(b.height for b in band) / height,
                lines=tuple(lines),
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

        from frameflow.media.extraction.caption_tracks import MIN_SUBTITLE_SCORE, subtitle_score

        def score(band: Any) -> float:
            return subtitle_score(band.rect, band.confidence, region)

        chosen = max(bands, key=score)
        if score(chosen) < MIN_SUBTITLE_SCORE:
            return OcrResult("", None)
        self.last_subtitle_bounds = chosen.rect
        return OcrResult(chosen.text, chosen.confidence)


def create_rapidocr(
    spec: ModelSpec, model_dir: Path, device: DevicePreference, *, parallel: bool = False
) -> RapidOcrBackend:
    return RapidOcrBackend(spec, model_dir, device, parallel=parallel)
