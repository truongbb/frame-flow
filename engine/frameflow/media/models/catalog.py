"""Pinned model catalog.

Entries must come from the Phase-0 ledger (exact URLs, sizes, SHA-256 and licenses).
No production model has been pinned yet (feasibility gates for OCR/ASR/separation are
not passed), so the catalog is intentionally empty: the app lists no installable model
rather than inventing hashes. Tests use their own catalog.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ModelArea = Literal["ocr", "asr", "separation"]


@dataclass(frozen=True)
class ModelFile:
    rel_path: str
    url: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    area: ModelArea
    backend: str
    version: str
    files: tuple[ModelFile, ...]
    license: str
    default: bool

    @property
    def size_bytes(self) -> int:
        return sum(f.size_bytes for f in self.files)


MODEL_CATALOG: tuple[ModelSpec, ...] = ()
