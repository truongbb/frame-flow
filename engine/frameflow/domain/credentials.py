from __future__ import annotations

from frameflow.domain.enums import (
    CredentialKindField,
    CredentialStatus,
    CredentialStatusField,
    PlatformField,
)
from frameflow.domain.types import DomainModel, RelPath, UtcTimestamp


class SourceCredential(DomainModel):
    platform: PlatformField
    kind: CredentialKindField
    encrypted_path: RelPath
    imported_at: UtcTimestamp
    last_success_at: UtcTimestamp | None = None
    last_failure_at: UtcTimestamp | None = None
    last_failure_code: str | None = None
    status: CredentialStatusField = CredentialStatus.unverified
