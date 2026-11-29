"""Business-day clock tests (ADR-005): boundaries, DST, extraction cutoff."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from common.engine.clock import (
    day_bounds,
    day_end_us,
    day_start_us,
    extraction_at,
    from_us,
    to_us,
)

NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")


@pytest.mark.parametrize(
    ("day", "hours"),
    [
        (date(2025, 3, 8), 24.0),  # normal Saturday
        (date(2025, 3, 9), 23.0),  # spring-forward Sunday
        (date(2025, 11, 1), 24.0),  # normal Saturday
        (date(2025, 11, 2), 25.0),  # fall-back Sunday
    ],
)
def test_day_length_across_dst(day: date, hours: float) -> None:
    start, end = day_bounds(day, NY)
    length = (end - start).total_seconds() / 3600
    assert length == hours


def test_day_bounds_are_utc_instants() -> None:
    start, end = day_bounds(date(2025, 6, 1), NY)
    assert start.tzinfo is not None and end.tzinfo is not None
    assert start.astimezone(NY).hour == 0
    assert (end - start) == timedelta(days=1)


def test_extraction_at_is_next_day_cutoff_utc() -> None:
    at = extraction_at(date(2025, 6, 1), time(2, 0), NY)
    assert at.astimezone(NY).date() == date(2025, 6, 2)
    assert at.astimezone(NY).hour == 2


def test_to_us_and_from_us_round_trip() -> None:
    moment = datetime(2025, 6, 1, 12, 30, 15, tzinfo=UTC)
    assert from_us(to_us(moment)) == moment


def test_to_us_rejects_naive() -> None:
    with pytest.raises(ValueError):
        to_us(datetime(2025, 6, 1, 12, 0))  # noqa: DTZ001 - naive on purpose


def test_day_start_us_matches_bounds() -> None:
    day = date(2025, 1, 15)
    assert day_start_us(day, NY) == to_us(day_bounds(day, NY)[0])
    assert day_end_us(day, NY) == to_us(day_bounds(day, NY)[1])
