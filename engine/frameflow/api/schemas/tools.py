from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from frameflow.api.schemas.common import ApiModel
from frameflow.domain.enums import CredentialKindField, CredentialStatusField
from frameflow.domain.job import Job
from frameflow.domain.types import Sha256Hex, UtcTimestamp


class SourceCredentialView(ApiModel):
    platform: Literal["bilibili", "douyin", "rednote", "tiktok", "facebook", "youtube"]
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


class YtDlpUpdate(ApiModel):
    """The version to switch to; null installs the newest release."""

    version: Annotated[str, Field(pattern=r"^\d{4}\.\d{2}\.\d{2}(\.\d+)?$")] | None = None


class YtDlpVersionView(ApiModel):
    version: str
    published_at: str | None
    installed: bool
    is_active: bool


class YtDlpVersions(ApiModel):
    """Versions to switch to, newest first. ``online`` is false when GitHub could not be reached:
    the list then holds only the copies on this computer."""

    versions: list[YtDlpVersionView]
    online: bool


class ToolsState(ApiModel):
    ytdlp: YtDlpState


class JobAccepted(ApiModel):
    job_id: str
