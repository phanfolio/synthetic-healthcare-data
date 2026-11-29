from __future__ import annotations

from datetime import timedelta

import polars as pl

from common.simulation.rng import RNGManager
from common.validation.checks import check_non_overlapping_intervals
from projects.behavioral_telehealth.generators.schedule import ScheduleGenerator


def _gen(config, period, seed: int = 1) -> ScheduleGenerator:
    rng = RNGManager(seed)
    return ScheduleGenerator(
        config, period, rng.stream("schedule.template"), rng.stream("schedule.time_off")
    )


def _provider_ids(config) -> set[str]:
    return {f"PROV_{i:04d}" for i in range(config.num_providers)}


def test_schedules_domains(config, period):
    sched = _gen(config, period).schedules()
    provider_ids = _provider_ids(config)
    assert sched
    for s in sched:
        assert s["provider_id"] in provider_ids
        assert 0 <= s["day_of_week"] <= 6
        assert 0 <= s["start_minute"] < s["end_minute"]


def test_time_off_domains(config, period):
    off = _gen(config, period).time_off()
    provider_ids = _provider_ids(config)
    for t in off:
        assert t["provider_id"] in provider_ids
        assert t["start_date"] <= t["end_date"]


def test_slots_referential_and_valid(config, period):
    gen = _gen(config, period)
    slots = gen.slots(gen.schedules(), gen.time_off())
    provider_ids = _provider_ids(config)
    assert slots
    duration = timedelta(minutes=config.appointment_duration_minutes)
    for s in slots:
        assert s["provider_id"] in provider_ids
        assert s["status"] in {"available", "blocked"}
        assert s["slot_end"] - s["slot_start"] == duration


def test_slots_non_overlapping(config, period):
    gen = _gen(config, period)
    slots = gen.slots(gen.schedules(), gen.time_off())
    df = pl.DataFrame(slots)
    findings = check_non_overlapping_intervals(df, "provider_id", "slot_start", "slot_end", "slot")
    assert findings == []


def test_slots_respect_schedule_window(config, period):
    gen = _gen(config, period)
    schedules = gen.schedules()
    slots = gen.slots(schedules, gen.time_off())
    by_provider = {}
    for s in schedules:
        by_provider.setdefault(s["provider_id"], []).append(
            (s["day_of_week"], s["start_minute"], s["end_minute"])
        )
    for slot in slots:
        dow = slot["slot_start"].weekday()
        minutes = slot["slot_start"].hour * 60 + slot["slot_start"].minute
        windows = by_provider[slot["provider_id"]]
        assert any(d == dow and start <= minutes < end for d, start, end in windows)
