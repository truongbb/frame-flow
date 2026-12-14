from __future__ import annotations

from typing import Literal
from frameflow.api.schemas.common import ApiModel
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.render import RenderSpecValue
from frameflow.domain.types import NormalizedRect, UUIDStr

class SetupPut(ApiModel):
    expected_editor_revision: int
    expected_active_extraction_id: UUIDStr | None = None
    expected_extraction_config_revision: int | None = None
    render_spec: RenderSpecValue
    extraction_region: NormalizedRect | None = None
    extraction_mode: Literal["ocr", "asr", "hybrid", "embedded"] | None = None
    localization_settings: LocalizationSettings | None = None

class SetupResponse(ApiModel):
    editor_revision: int
    extraction_config_revision: int | None
    render_spec_revision: int

class SourceStartRequest(ApiModel):
    expected_editor_revision: int
    expected_extraction_config_revision: int | None = None
    until: Literal["voiced", "preview_rendered"] = "preview_rendered"

class SourceStartResponse(ApiModel):
    started: bool
    job_ids: list[UUIDStr]

class VoiceReferenceResponse(ApiModel):
    editor_revision: int
    artifact_id: UUIDStr | None = None
    reference_sha256: str | None = None
