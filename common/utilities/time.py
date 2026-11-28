from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from common.config.models import SimulationPeriod


def as_utc(dt: datetime) -> datetime:
    """Convert an aware datetime to UTC; reject naive datetimes."""
    if dt.tzinfo is None:
        raise ValueError("naive datetime has no timezone; pass an aware datetime")
    return dt.astimezone(UTC)


def localize(dt: datetime, tz: ZoneInfo) -> datetime:
    """Attach a time zone to a naive datetime (no conversion)."""
    if dt.tzinfo is not None:
        raise ValueError("datetime is already aware")
    return dt.replace(tzinfo=tz)


class SimClock:
    """Day-granular clock over a simulation period, in the configured time zone."""

    def __init__(self, period: SimulationPeriod) -> None:
        self.period = period

    @property
    def tz(self) -> ZoneInfo:
        return self.period.tz

    def day_at(self, d: date) -> datetime:
        """Start-of-day (midnight) timestamp for a date in the period's time zone."""
        return datetime.combine(d, time.min, tzinfo=self.tz)

    def iter_days(self) -> Iterator[date]:
        d = self.period.start
        while d <= self.period.end:
            yield d
            d += timedelta(days=1)

    def day_index(self, d: date) -> int:
        """Zero-based index of a date within the simulation period."""
        return (d - self.period.start).days

    def add_days(self, d: date, n: int) -> date:
        return d + timedelta(days=n)
