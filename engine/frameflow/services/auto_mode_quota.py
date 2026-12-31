"""Conservative quota deadlines from parsed provider metadata, never model guesses."""

from datetime import datetime, timedelta

from frameflow.ai.usage import get_snapshot


def quota_resume_at(connection_id: str, now: datetime, retry_after_s: object = None) -> datetime:
    deadlines: list[datetime] = []
    snapshot = get_snapshot(connection_id)
    if snapshot is not None:
        values = [snapshot.retry_at]
        values.extend(
            w.resets_at
            for w in snapshot.windows
            if w.used_percent is not None and w.used_percent >= 100
        )
        values.extend(
            limit.resets_at
            for limit in (snapshot.requests, snapshot.tokens)
            if limit is not None and limit.remaining is not None and limit.remaining <= 0
        )
        for value in values:
            if value:
                try:
                    moment = datetime.fromisoformat(value)
                    if moment.tzinfo is not None and moment > now:
                        deadlines.append(moment)
                except ValueError:
                    pass
    if isinstance(retry_after_s, int | float) and 0 <= retry_after_s <= 365 * 24 * 3600:
        deadlines.append(now + timedelta(seconds=retry_after_s))
    # With no reset metadata, one scheduled attempt after ten minutes plus the buffer is
    # preferable to repeatedly asking a provider with no quota for more requests.
    return max(deadlines, default=now + timedelta(minutes=10)) + timedelta(minutes=15)
