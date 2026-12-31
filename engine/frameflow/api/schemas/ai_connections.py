from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

AIProtocol = Literal["gemini_native", "openai_chat_completions", "anthropic_messages"]
ProbeStatus = Literal["untested", "ok", "auth_failed", "rate_limited", "unreachable", "failed"]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Provider = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,48}$")]
BaseURL = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)]
ModelID = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
TimeoutSeconds = Annotated[float, Field(ge=1, le=300)]
Revision = Annotated[int, Field(ge=1)]

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


class AIConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Label
    provider: Provider = "gemini"
    protocol: AIProtocol = "gemini_native"
    base_url: BaseURL = DEFAULT_GEMINI_BASE_URL
    model: ModelID
    timeout_s: TimeoutSeconds = 60


class AIConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: Revision
    label: Label | None = None
    provider: Provider | None = None
    protocol: AIProtocol | None = None
    base_url: BaseURL | None = None
    model: ModelID | None = None
    timeout_s: TimeoutSeconds | None = None


class AIConnectionCredential(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr
    expected_revision: Revision | None = None


class AIConnectionEnabled(BaseModel):
    """Turn a connection on or off. Not part of its configuration: the revision does not change,
    so runs already using the connection go on."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool


class AIModelsDraft(BaseModel):
    """An unsaved connection whose models are listed; its key is used once and never stored."""

    model_config = ConfigDict(extra="forbid")
    protocol: AIProtocol
    base_url: BaseURL
    api_key: SecretStr | None = None
    timeout_s: TimeoutSeconds = 60


class AIConnectionView(BaseModel):
    id: str
    label: str
    provider: str
    protocol: AIProtocol
    base_url: str
    model: str
    timeout_s: float
    revision: int
    enabled: bool = True  # off: never picked for a new AI run
    key_present: bool
    key_hint: str | None = None  # masked; null when no key is saved or it is not known yet
    capabilities: dict[str, bool | None]
    probe_status: ProbeStatus
    probe_detail: str | None = None
    updated_at: str


class AIConnectionsView(BaseModel):
    connections: list[AIConnectionView]


class AIModelView(BaseModel):
    id: str
    label: str


class AIModelsView(BaseModel):
    models: list[AIModelView]
