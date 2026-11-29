from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time, timedelta

import numpy as np

from common.config.models import SimulationPeriod
from common.generators.base import Generator
from common.utilities.time import SimClock

from ..config.models import BehavioralTelehealthConfig


def _in_time_off(d, ranges) -> bool:
    return any(start <= d <= end for start, end in ranges)


class ScheduleGenerator(Generator):
    """Generates provider working schedules, time-off, and slot-level availability.

    Availability is materialized at the appointment-slot grain (not as an
    aggregate weekly capacity) so the scheduling simulation can consume and
    release individual slots.
    """

    def __init__(
        self,
        config: BehavioralTelehealthConfig,
        period: SimulationPeriod,
        template_rng: np.random.Generator,
        time_off_rng: np.random.Generator,
    ) -> None:
        super().__init__(template_rng)
        self.config = config
        self.period = period
        self._time_off_rng = time_off_rng

    def schedules(self) -> list[dict]:
        records = []
        for i in range(self.config.num_providers):
            provider_id = f"PROV_{i:04d}"
            n_days = int(
                self.rng.integers(self.config.min_working_days, self.config.max_working_days + 1)
            )
            days = self.rng.choice(range(5), size=n_days, replace=False)
            start_hour = int(
                self.rng.integers(
                    self.config.workday_start_hour_min, self.config.workday_start_hour_max + 1
                )
            )
            end_hour = int(
                self.rng.integers(
                    self.config.workday_end_hour_min, self.config.workday_end_hour_max + 1
                )
            )
            for dow in sorted(int(d) for d in days):
                records.append(
                    {
                        "provider_id": provider_id,
                        "day_of_week": dow,
                        "start_minute": start_hour * 60,
                        "end_minute": end_hour * 60,
                    }
                )
        return records

    def time_off(self) -> list[dict]:
        rng = self._time_off_rng
        records = []
        for i in range(self.config.num_providers):
            provider_id = f"PROV_{i:04d}"
            n_blocks = int(
                rng.integers(self.config.min_time_off_blocks, self.config.max_time_off_blocks + 1)
            )
            for _ in range(n_blocks):
                start = self.period.start + timedelta(
                    days=int(
                        rng.integers(
                            0,
                            max(
                                1, self.period.days - self.config.time_off_latest_start_offset_days
                            ),
                        )
                    )
                )
                length = int(
                    rng.integers(self.config.min_time_off_days, self.config.max_time_off_days + 1)
                )
                end = start + timedelta(days=length)
                records.append({"provider_id": provider_id, "start_date": start, "end_date": end})
        return records

    def slots(
        self,
        schedules: list[dict],
        time_off: list[dict],
        duration_minutes: int | None = None,
    ) -> list[dict]:
        duration = duration_minutes or self.config.appointment_duration_minutes

        sched: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
        for s in schedules:
            sched[s["provider_id"]].append((s["day_of_week"], s["start_minute"], s["end_minute"]))

        off: dict[str, list[tuple]] = defaultdict(list)
        for t in time_off:
            off[t["provider_id"]].append((t["start_date"], t["end_date"]))

        records = []
        slot_index = 0
        clock = SimClock(self.period)
        for provider_id in sorted(sched):
            off_ranges = off.get(provider_id, [])
            for d in clock.iter_days():
                dow = d.weekday()
                for day_of_week, start_minute, end_minute in sched[provider_id]:
                    if day_of_week != dow:
                        continue
                    for minute in range(start_minute, end_minute, duration):
                        slot_start = datetime.combine(
                            d, time(minute // 60, minute % 60), tzinfo=clock.tz
                        )
                        slot_end = slot_start + timedelta(minutes=duration)
                        status = "blocked" if _in_time_off(d, off_ranges) else "available"
                        records.append(
                            {
                                "slot_id": f"SLOT_{slot_index:08d}",
                                "provider_id": provider_id,
                                "slot_start": slot_start,
                                "slot_end": slot_end,
                                "status": status,
                            }
                        )
                        slot_index += 1
        return records
