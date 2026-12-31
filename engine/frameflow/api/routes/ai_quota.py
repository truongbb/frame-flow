from fastapi import APIRouter

from frameflow.ai import runtime
from frameflow.ai.usage import QuotaLimit, QuotaWindow, UsageSnapshot
from frameflow.api.deps import ContextDep
from frameflow.api.errors import ERROR_RESPONSES
from frameflow.api.schemas.common import ApiModel
from frameflow.errors import ValidationFailed
from frameflow.services.quota_status import QuotaStatus, quota_status

router = APIRouter(tags=["ai"])


class AIQuotaWindowView(ApiModel):
    """A time window with a used share (Codex-style primary / secondary window)."""

    name: str
    used_percent: float | None
    window_minutes: int | None
    resets_at: str | None


class AIQuotaLimitView(ApiModel):
    """Requests or tokens counted in the provider's current window."""

    limit: float | None
    remaining: float | None
    resets_at: str | None


class AIQuotaUsageView(ApiModel):
    """The provider's latest quota numbers. Nothing is guessed: empty when it reported none."""

    reported: bool
    # Which headers the numbers came from: openai, anthropic, codex, gemini or retry_after.
    source: str | None
    captured_at: str | None
    last_success_at: str | None
    windows: list[AIQuotaWindowView]
    requests: AIQuotaLimitView | None
    tokens: AIQuotaLimitView | None
    retry_after_s: float | None
    retry_at: str | None
    quota_ids: list[str]


class AIQuotaStatusView(ApiModel):
    """Whether AI runs wait for quota on the connection the workflow uses."""

    exhausted: bool
    connection_id: str | None
    label: str | None
    runs_affected: int
    # Connections that are turned on: more than one means the user can pick another in the workflow.
    enabled_connections: int
    # When the oldest affected run stopped; changes with each new occurrence.
    since: str | None
    usage: AIQuotaUsageView | None
    # Set by POST /ai-quota-status/check when the provider did not answer the check usefully.
    check_error: str | None = None


def _limit(value: QuotaLimit | None) -> AIQuotaLimitView | None:
    if value is None:
        return None
    return AIQuotaLimitView(limit=value.limit, remaining=value.remaining, resets_at=value.resets_at)


def _window(value: QuotaWindow) -> AIQuotaWindowView:
    return AIQuotaWindowView(
        name=value.name,
        used_percent=value.used_percent,
        window_minutes=value.window_minutes,
        resets_at=value.resets_at,
    )


def _usage(value: UsageSnapshot | None) -> AIQuotaUsageView | None:
    if value is None:
        return None
    return AIQuotaUsageView(
        reported=value.reported,
        source=value.kind,
        captured_at=value.captured_at,
        last_success_at=value.last_success_at,
        windows=[_window(w) for w in value.windows],
        requests=_limit(value.requests),
        tokens=_limit(value.tokens),
        retry_after_s=value.retry_after_s,
        retry_at=value.retry_at,
        quota_ids=list(value.quota_ids),
    )


def _view(s: QuotaStatus) -> AIQuotaStatusView:
    return AIQuotaStatusView(
        exhausted=s.exhausted,
        connection_id=s.connection_id,
        label=s.label,
        runs_affected=s.runs_affected,
        enabled_connections=s.enabled_connections,
        since=s.since,
        usage=_usage(s.usage),
    )


@router.get("/ai-quota-status", response_model=AIQuotaStatusView, responses=ERROR_RESPONSES)
def ai_quota_status(ctx: ContextDep) -> AIQuotaStatusView:
    return _view(quota_status(ctx.db.connection()))


@router.post("/ai-quota-status/check", response_model=AIQuotaStatusView, responses=ERROR_RESPONSES)
def check_ai_quota(ctx: ContextDep) -> AIQuotaStatusView:
    """Send one tiny request on the workflow's connection so its quota headers are read again."""
    selected = quota_status(ctx.db.connection()).connection_id
    if selected is None:
        raise ValidationFailed("Choose an AI connection in the workflow settings first")
    failure = runtime.refresh_usage(ctx, selected)
    return _view(quota_status(ctx.db.connection())).model_copy(update={"check_error": failure})
