"""Per-video setup wire models (plan B §4.3-§4.4c)."""

from __future__ import annotations

from typing import Literal

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import ExtractionModeField
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.render import RenderSpecValue
from frameflow.domain.types import NormalizedRect, PositiveMs, UUIDStr

StartUntil = Literal["translated", "voiced", "preview_rendered"]


class SetupPut(ApiModel):
    expected_editor_revision: int
    expected_active_extraction_id: UUIDStr | None = None
    # None when the source has no extraction settings yet.
    expected_extraction_config_revision: int | None = None
    render_spec: RenderSpecValue
    # Omit to use the subtitle box as the OCR region; when given it must equal the box.
    extraction_region: NormalizedRect | None = None
    extraction_mode: ExtractionModeField | None = None
    # Omit to keep the stored settings (seeded with the free local defaults when none exist).
    localization_settings: LocalizationSettings | None = None


class SetupResponse(ApiModel):
    editor_revision: int
    extraction_config_revision: int | None
    render_spec_revision: int
    # As stored: the subtitle box's linked blur mask is created/moved/removed by the save.
    render_spec: RenderSpecValue
    localization_settings: LocalizationSettings | None


class SourceStartRequest(ApiModel):
    expected_editor_revision: int
    expected_extraction_config_revision: int | None = None
    until: StartUntil = "preview_rendered"
    start_from: Literal["download", "extract", "translate", "tts"] | None = None


class SourceStartResponse(ApiModel):
    started: bool
    job_ids: list[UUIDStr]
    # AI modes: the run this Start queued (or the one already active).
    ai_run_id: UUIDStr | None = None


class StartReadyRequest(ApiModel):
    until: StartUntil = "preview_rendered"


class StartReadyItem(ApiModel):
    source_id: UUIDStr
    started: bool
    job_ids: list[UUIDStr]
    error_code: str | None = None
    ai_run_id: UUIDStr | None = None


class StartReadyResponse(ApiModel):
    batch_id: UUIDStr
    results: list[StartReadyItem]


class VoiceReferenceResponse(ApiModel):
    editor_revision: int
    localization_settings: LocalizationSettings


class AppliedPresetPut(ApiModel):
    preset_id: UUIDStr
    # The preset revision the user applied (captured at Apply time, not at Save time).
    preset_revision: PositiveMs


class AppliedPresetResponse(ApiModel):
    preset_id: UUIDStr
    preset_revision: PositiveMs
