"""Business-day clock helpers (ADR-005).

Business day D is ``[D 00:00, D+1 00:00)`` in the project's ``home_timezone``.
Every exported instant is UTC microseconds internally; local wall times only
exist at boundaries and extraction cutoffs. The batch for day D has
``_extracted_at`` = D+1 at ``extract.cutoff_local`` (default 02:00) local,
converted to UTC.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

US = 1_000_000


def to_us(moment: datetime) -> int:
    """UTC epoch microseconds for a timezone-aware datetime."""
    if moment.tzinfo is None:
        raise ValueError("naive datetime has no instant; construct through the clock")
    return int(moment.timestamp() * US)


def from_us(us: int) -> datetime:
    """Timezone-aware UTC datetime from epoch microseconds."""
    return datetime.fromtimestamp(us / US, tz=ZoneInfo("UTC"))


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """``(start, end)`` UTC instants of the business day ``day`` in ``tz``."""
    start_local = datetime.combine(day, time.min, tzinfo=tz)
    end_local = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start_local.astimezone(ZoneInfo("UTC")), end_local.astimezone(ZoneInfo("UTC"))


def day_start_us(day: date, tz: ZoneInfo) -> int:
    start, _end = day_bounds(day, tz)
    return to_us(start)


def day_end_us(day: date, tz: ZoneInfo) -> int:
    _start, end = day_bounds(day, tz)
    return to_us(end)


def extraction_at(day: date, cutoff_local: time, tz: ZoneInfo) -> datetime:
    """The ``_extracted_at`` instant of day D's batch: D+1 at the cutoff."""
    local = datetime.combine(day + timedelta(days=1), cutoff_local, tzinfo=tz)
    return local.astimezone(ZoneInfo("UTC"))


def local_date(moment: datetime, tz: ZoneInfo) -> date:
    """The business date an instant belongs to in ``tz``."""
    if moment.tzinfo is None:
        raise ValueError("naive datetime has no instant")
    return moment.astimezone(tz).date()


def add_local_days(day: date, days: int, tz: ZoneInfo, at_local: time) -> datetime:
    """A UTC instant ``days`` business days after ``day`` at ``at_local``."""
    local = datetime.combine(day + timedelta(days=days), at_local, tzinfo=tz)
    return local.astimezone(ZoneInfo("UTC"))
