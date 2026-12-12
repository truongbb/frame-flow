from __future__ import annotations

from typing import Annotated

from pydantic import Field

from frameflow.domain.enums import ProviderRequestStatusField
from frameflow.domain.types import DomainModel, Sha256Hex, UtcTimestamp, UUIDStr


class ProviderRequest(DomainModel):
    id: UUIDStr
    job_attempt_id: UUIDStr
    segment_id: UUIDStr | None
    provider: str
    operation: str
    request_hash: Sha256Hex
    idempotency_key: str | None
    status: ProviderRequestStatusField
    reserved_cost: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    response_artifact_id: UUIDStr | None = None
    response_hash: Sha256Hex | None = None
    created_at: UtcTimestamp
    resolved_at: UtcTimestamp | None = None
    acknowledged_at: UtcTimestamp | None = None


class SpendLimit(DomainModel):
    provider: str
    billing_unit: str
    unit_price: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None
    daily_cap: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    updated_at: UtcTimestamp
