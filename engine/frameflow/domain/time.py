from datetime import UTC, datetime, time, timedelta, tzinfo
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


def format_utc(dt: datetime) -> str:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Aware datetime required")
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_utc(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    if format_utc(dt) != s:
        raise ValueError("Canonical UTC timestamp required")
    return dt


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class FrozenClock:
    def __init__(self, start: datetime):
        format_utc(start)
        self._now = start.astimezone(UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, ms: int) -> None:
        self._now += timedelta(milliseconds=ms)


def local_day_start_utc(now_utc: datetime, tz: tzinfo | None = None) -> str:
    format_utc(now_utc)
    local = now_utc.astimezone(tz)
    midnight = (
        datetime.combine(local.date(), time.min, tzinfo=tz)
        if tz
        else datetime.combine(local.date(), time.min).astimezone()
    )
    return format_utc(midnight)
