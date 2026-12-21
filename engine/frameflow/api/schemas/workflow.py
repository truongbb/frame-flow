from __future__ import annotations

from typing import Annotated

from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.voice_engine import VoiceEngineField
from frameflow.domain.workflow import NOTE_MAX_CHARS, WorkflowMode
from frameflow.media.localization.voice_engine import VoiceEngineStatus

WorkflowModeIn = Annotated[WorkflowMode, Field(strict=False)]


class SourceWorkflowPut(ApiModel):
    mode: WorkflowModeIn | None
    note: Annotated[str, Field(max_length=NOTE_MAX_CHARS)] | None


class SourceWorkflowView(ApiModel):
    mode: WorkflowModeIn | None
    effective_mode: WorkflowModeIn
    note: str | None


class SourceVoiceEnginePut(ApiModel):
    voice_engine: VoiceEngineField | None


class SourceVoiceEngineView(ApiModel):
    voice_engine: VoiceEngineField | None
    effective_voice_engine: VoiceEngineField


class VoiceEnginesView(ApiModel):
    engines: list[VoiceEngineStatus]
