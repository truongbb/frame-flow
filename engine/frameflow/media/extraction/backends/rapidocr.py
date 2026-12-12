"""RapidOCR (Paddle-derived models on ONNX Runtime) adapter.

Observed working in Phase 0 (rapidocr-onnxruntime 1.4.4, CPU) on one sample; production
model files and pins are not yet in the catalog. Explicit local model paths only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from frameflow.media.extraction.backends import DevicePreference, OcrResult, UsedModel
from frameflow.media.models.catalog import ModelSpec

if TYPE_CHECKING:
    import numpy as np


class RapidOcrBackend:
    def __init__(self, spec: ModelSpec, model_dir: Path) -> None:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]

        files = {Path(f.rel_path).stem: model_dir / f.rel_path for f in spec.files}
        self._engine = RapidOCR(
            det_model_path=str(files["det"]),
            rec_model_path=str(files["rec"]),
            cls_model_path=str(files["cls"]) if "cls" in files else None,
        )
        self.used = UsedModel("ocr", spec.backend, spec.model_id, spec.version, "cpu")

    def recognize(self, image: np.ndarray) -> OcrResult:
        result, _ = self._engine(image)
        if not result:
            return OcrResult("", None)
        lines = sorted(result, key=lambda r: min(p[1] for p in r[0]))
        texts = [str(r[1]).strip() for r in lines if str(r[1]).strip()]
        scores = [float(r[2]) for r in lines if str(r[1]).strip()]
        if not texts:
            return OcrResult("", None)
        return OcrResult("\n".join(texts), sum(scores) / len(scores))


def create_rapidocr(spec: ModelSpec, model_dir: Path, device: DevicePreference) -> RapidOcrBackend:
    return RapidOcrBackend(spec, model_dir)
