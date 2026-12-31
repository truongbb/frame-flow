"""Per-video setup wire models (plan B §4.3-§4.4c)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import ExtractionModeField
from frameflow.domain.library import StyleFieldList
from frameflow.domain.preset import LocalizationSettings
from frameflow.domain.render import RenderSpecValue
from frameflow.domain.types import NormalizedRect, PositiveMs, UUIDStr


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
    # Style fields this save set from a library style or a preset: not user-owned (design 7.6).
    library_style_fields: StyleFieldList = Field(default_factory=list)


class SetupResponse(ApiModel):
    editor_revision: int
    extraction_config_revision: int | None
    render_spec_revision: int
    # As stored: the subtitle box's linked blur mask is created/moved/removed by the save.
    render_spec: RenderSpecValue
    localization_settings: LocalizationSettings | None


class SourceStartRequest(ApiModel):
    expected_editor_revision: int
    # Where the restart begins (absent = "translate" = the full AI run):
    # "download": fetch (and proxy) a source that is not downloaded yet, then run the AI.
    # "voice": a new AI run that treats the translation as approved (409 if not translated).
    # "preview": no AI run; render a preview from the current voice (409 if the voice is stale).
    start_from: Literal["download", "translate", "voice", "preview"] | None = None


class SourceStartResponse(ApiModel):
    started: bool
    job_ids: list[UUIDStr]
    # The AI run this Start queued (or the one already active).
    ai_run_id: UUIDStr | None = None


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
