from __future__ import annotations

from typing import Literal

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import CredentialKindField, CredentialStatusField
from frameflow.domain.job import Job
from frameflow.domain.types import Sha256Hex, UtcTimestamp


class SourceCredentialView(ApiModel):
    platform: Literal["bilibili", "douyin", "rednote"]
    present: bool
    kind: CredentialKindField | None
    status: CredentialStatusField | None
    imported_at: UtcTimestamp | None
    last_success_at: UtcTimestamp | None
    last_failure_at: UtcTimestamp | None
    last_failure_code: str | None


class ToolInstallView(ApiModel):
    id: str
    version: str
    sha256: Sha256Hex
    installed_at: UtcTimestamp
    is_active: bool


class YtDlpState(ApiModel):
    active: ToolInstallView | None
    previous: ToolInstallView | None
    installs: list[ToolInstallView]
    update_job: Job | None


class ToolsState(ApiModel):
    ytdlp: YtDlpState


class JobAccepted(ApiModel):
    job_id: str
