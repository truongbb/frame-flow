"""M4 provider settings, translate and voice request/response models."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, SecretStr, StringConstraints

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.localization import ProviderRoleField
from frameflow.domain.types import UUIDStr
from frameflow.providers.base import AdapterCapabilities, ProviderAvailability

ProviderId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]
Money = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class ProviderSettingsItem(ApiModel):
    provider_id: ProviderId
    role: ProviderRoleField
    adapter: str
    model: str | None = None
    options: dict[str, str] = Field(default_factory=dict)
    unit_price: Money | None = None
    daily_cap: Money | None = None


class ProviderSettingsPut(ApiModel):
    providers: list[ProviderSettingsItem]  # full replacement


class ProviderSettingsView(ProviderSettingsItem):
    billing_unit: str
    key_present: bool
    capabilities: AdapterCapabilities
    usage_today: float
    # Keyless local adapters only (Ollama reachable / model pulled, F5 model installed).
    availability: ProviderAvailability | None = None


class ProviderSettingsResponse(ApiModel):
    providers: list[ProviderSettingsView]
    adapters: dict[str, AdapterCapabilities] = Field(default_factory=dict)


class ProviderCredentialPut(ApiModel):
    value: Annotated[SecretStr, Field(min_length=1, max_length=2048)]


class ProviderCredentialState(ApiModel):
    provider_id: str
    key_present: bool


class TranslateRequest(ApiModel):
    expected_editor_revision: int
    segment_ids: list[UUIDStr] | None = None
    scope: Literal["stale"] | None = None  # exactly one of segment_ids / scope
    acknowledge_possible_charge: bool = False


class VoiceRequest(ApiModel):
    expected_editor_revision: int
    segment_ids: list[UUIDStr]  # [] = refit and reassemble only
    acknowledge_possible_charge: bool = False


class LocalizationJobCreated(ApiModel):
    job_id: str
    segment_ids: list[str]
