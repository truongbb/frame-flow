from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AIRunState = Literal[
    "queued",
    "running",
    "waiting_job",
    "waiting_auth",
    "waiting_quota",
    "waiting_review",
    "completed",
    "failed",
    "cancelled",
]


class AIRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: str = Field(min_length=1, max_length=100)
    expected_editor_revision: int = Field(ge=0, strict=True)
    max_turns: int = Field(default=20, ge=1, le=200, strict=True)
    max_repairs: int = Field(default=3, ge=0, le=50, strict=True)
    goal: str | None = Field(default=None, max_length=3000)


class AIRunResume(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_turns: int | None = Field(default=None, ge=1, le=200, strict=True)
    max_repairs: int | None = Field(default=None, ge=0, le=50, strict=True)
    request_timeout_s: int | None = Field(default=None, ge=1, le=300, strict=True)
    retry_model_request: bool = Field(default=False, strict=True)
    expected_editor_revision: int | None = Field(default=None, ge=0, strict=True)
    # The owner's answer to a paused run ("you may change every utterance's timing"): it reaches
    # the model as the owner's instruction, which the saved video note never did on resume.
    note: str | None = Field(default=None, max_length=3500)


class AIRunView(BaseModel):
    id: str
    source_id: str
    connection_id: str
    state: AIRunState
    step: str
    turn_count: int
    repair_count: int
    max_turns: int
    max_repairs: int
    request_timeout_s: int | None = None
    error_detail: str | None
    created_at: str
    updated_at: str
    issues: list[dict[str, Any]]
    changes: list[dict[str, Any]]
    usage: dict[str, int]
    # Set while a queued run waits for an automatic retry of a transient provider failure.
    retry_next_at: str | None = None
    retry_attempt: int | None = None
    retry_limit: int | None = None
    retry_code: str | None = None
    # Automatic retries made before the run paused or failed; null when it made none.
    auto_retries_used: int | None = None


class AIRunContinue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=2000)


class AIReviewOutcome(BaseModel):
    scope: str
    outcome: Literal["pass", "fail", "incomplete"]
    summary: str


class AIRunSummary(BaseModel):
    reviews: list[AIReviewOutcome]
    cues_changed: int = 0
    cues_translated: int = 0
    voice_chosen: str | None = None


class AIRunsView(BaseModel):
    runs: list[AIRunView]


class AIContentChange(BaseModel):
    command_id: str
    actor: Literal["ai", "user"]
    kind: Literal["segments", "speech"]
    base_editor_revision: int
    base_extraction_id: str | None
    reason: str
    evidence_ids: list[str]
    before: list[dict[str, Any]]
    after: list[dict[str, Any]]
    result: dict[str, Any]
    created_at: str
    reverts_command_id: str | None


class AIContentChanges(BaseModel):
    changes: list[AIContentChange]


class AIRevertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command_id: str = Field(min_length=1, max_length=100)
    expected_editor_revision: int = Field(ge=0, strict=True)


class AIRevertResponse(BaseModel):
    command_id: str
    kind: Literal["segments", "speech"]
    applied_revision: int
    speech_revision: int | None = None
