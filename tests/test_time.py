from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from common.config.models import SimulationPeriod
from common.utilities.time import SimClock, as_utc


def test_iter_days_and_index():
    period = SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 1, 10))
    clock = SimClock(period)
    days = list(clock.iter_days())
    assert len(days) == 10
    assert days[0] == date(2024, 1, 1)
    assert days[-1] == date(2024, 1, 10)
    assert clock.day_index(date(2024, 1, 1)) == 0
    assert clock.day_index(date(2024, 1, 10)) == 9


def test_as_utc_converts_and_rejects_naive():
    aware = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    assert as_utc(aware) == aware
    with pytest.raises(ValueError):
        as_utc(datetime(2024, 6, 1, 12, 0))  # noqa: DTZ001 - naive on purpose
