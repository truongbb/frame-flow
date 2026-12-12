"""The extraction result document (work_dir/extraction.json)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Literal

from frameflow.domain.enums import ExtractionModeField
from frameflow.domain.hashing import canonical_json, sha256_bytes
from frameflow.domain.types import DomainModel, Sha256Hex, UUIDStr


class ExtractionDocument(DomainModel):
    schema_version: Literal[1] = 1
    extraction_id: UUIDStr
    source_video_id: UUIDStr
    source_hash: Sha256Hex
    mode: ExtractionModeField
    config: dict[str, object]
    models: list[dict[str, str]]
    asr_input: str | None
    segments: list[dict[str, object]]
    unmatched_ocr: list[dict[str, object]]
    warnings: list[str]
    confidence_summary: dict[str, object]


def write_extraction_document(doc: ExtractionDocument, path: Path) -> str:
    """Write atomically (temp + fsync + rename) and return the file's sha256."""
    data = canonical_json(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return sha256_bytes(data)
