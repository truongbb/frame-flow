from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import Field

from frameflow.domain.types import DomainModel
from frameflow.domain.voice_engine import DEFAULT_VOICE_ENGINE, VoiceEngineField


class WorkflowMode(StrEnum):
    manual = "manual"
    ai_review = "ai_review"
    ai_auto = "ai_auto"


WorkflowModeField = Annotated[WorkflowMode, Field(strict=False)]

NOTE_MAX_CHARS = 3000


class WorkflowSettings(DomainModel):
    default_mode: WorkflowModeField = WorkflowMode.manual
    ai_connection_id: str | None = None
    max_turns: Annotated[int, Field(ge=1, le=200)] = 40
    max_repairs: Annotated[int, Field(ge=0, le=50)] = 5
    voice_engine: VoiceEngineField = DEFAULT_VOICE_ENGINE
