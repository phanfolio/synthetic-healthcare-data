"""M2 tests: providers, schedules, published availability, time off, turnover.

Uses the small fixture (tests/fixtures/dental_small.yaml), whose inflated
rates make every workforce path fire in a 20-day run from 2025-01-01:
resignations with replacements, vacation/training requests, sick calls,
floating dentists and the new location (delta, opening 2025-01-13).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl
import pytest
import yaml

from common.engine.runner import ProjectRunner
from common.engine.truth import materialize
from projects.dental_outpatient.config.models import validate_params
from projects.dental_outpatient.model.org import holiday_dates
from projects.dental_outpatient.model.workforce import role_counts
from projects.dental_outpatient.tests.test_org import FIXTURE, LAST, REPO, START, _runner

TZ = ZoneInfo("America/Chicago")
CFG = validate_params(yaml.safe_load((REPO / FIXTURE).read_text()))
FACILITIES = {f"DFAC_{i + 1:08d}": f for i, f in enumerate(CFG.organization.facilities)}
HOLIDAYS = holiday_dates(CFG, START)


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _runner(tmp_path_factory.mktemp("dental_wf"))


def _truth(runner: ProjectRunner, entity: str, as_of: date = LAST) -> pl.DataFrame:
    return materialize(runner, as_of, entity)


def _all_versions(runner: ProjectRunner, entity: str) -> pl.DataFrame:
    """Every delivered version of an entity table (ground truth, all batches)."""
    from common.contract import layout
    from common.contract.batch import batch_id_for

    spec = runner.defn.catalog[entity]
    frames = []
    day = START - timedelta(days=1)
    while day <= LAST:
        rel = layout.ground_truth_part(
            spec.source_system, entity, day, batch_id_for(runner.run.prefix, day)
        )
        if runner.storage.exists(rel):
            import io

            frames.append(pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel))))
        day += timedelta(days=1)
    return pl.concat(frames, how="diagonal_relaxed")


def _local(ts: datetime) -> datetime:
    return ts.astimezone(TZ)


# ---------------------------------------------------------------------------
# roster


def test_initial_roster_matches_staffing_ratios(runner: ProjectRunner) -> None:
    day0 = _truth(runner, "provider", START - timedelta(days=1))
    primary = _truth(runner, "provider_facility_assignment", START - timedelta(days=1)).filter(
        pl.col("is_primary")
    )
    joined = day0.join(primary.select("provider_id", "facility_id"), on="provider_id")
    for fid, fac in FACILITIES.items():
        if fac.opening_date > START:
            continue  # the new location staffs up through offers
        counts = joined.filter(pl.col("facility_id") == fid).group_by("provider_role").len()
        got = dict(zip(counts["provider_role"], counts["len"], strict=True))
        assert got == role_counts(CFG, fac.operatories), fid


def test_new_location_staff_start_before_opening(runner: ProjectRunner) -> None:
    delta = "DFAC_00000004"
    staff = (
        _truth(runner, "provider_facility_assignment")
        .filter((pl.col("facility_id") == delta) & pl.col("is_primary"))
        .join(_truth(runner, "provider"), on="provider_id")
    )
    opening = date(2025, 1, 13)
    # The opening roster: lean staff start before opening, the rest on the
    # top-up date (opening + full_staffing_month, 0 in the fixture). Later
    # hires are turnover replacements.
    roster = staff.filter(pl.col("hire_date") <= opening)
    assert roster.height == sum(role_counts(CFG, 5).values())
    assert roster.filter(pl.col("hire_date") < opening).height >= 3  # one per role
    assert staff.filter(pl.col("hire_date") > opening).height == staff.height - roster.height
    avail = _all_versions(runner, "provider_availability").filter(pl.col("facility_id") == delta)
    assert avail.height > 0
    assert (avail["work_date"] >= date(2025, 1, 13)).all()


# ---------------------------------------------------------------------------
# availability


def test_availability_never_overlaps_and_one_location_per_day(runner: ProjectRunner) -> None:
    avail = _all_versions(runner, "provider_availability").unique(
        "provider_availability_id", keep="last"
    )
    per_day = avail.group_by("provider_id", "work_date").agg(pl.col("facility_id").n_unique())
    assert (per_day["facility_id"] == 1).all()
    for (_pid,), group in avail.group_by("provider_id"):
        rows = group.sort("start_at").to_dicts()
        for a, b in pairwise(rows):
            assert a["end_at"] <= b["start_at"], (a, b)


def test_availability_respects_hours_holidays_hire_and_termination(runner: ProjectRunner) -> None:
    avail = _all_versions(runner, "provider_availability").unique(
        "provider_availability_id", keep="last"
    )
    providers = _truth(runner, "provider").select(
        "provider_id", "provider_role", "hire_date", "termination_date"
    )
    rows = avail.join(providers, on="provider_id").to_dicts()
    assert rows
    for r in rows:
        fac = FACILITIES[r["facility_id"]]
        work_date = r["work_date"]
        assert r["provider_role"] in ("dentist", "hygienist")
        assert work_date not in HOLIDAYS
        assert work_date >= fac.opening_date
        assert work_date >= r["hire_date"]
        if r["status"] == "published" and r["termination_date"] is not None:
            assert work_date <= r["termination_date"]
        hours = {h.weekday: (h.open, h.close) for h in CFG.organization.hours_profiles[fac.hours]}
        assert work_date.weekday() in hours
        open_, close = hours[work_date.weekday()]
        start, end = _local(r["start_at"]), _local(r["end_at"])
        assert start.date() == work_date == end.date()
        assert open_ <= start.strftime("%H:%M") and end.strftime("%H:%M") <= close
        assert r["is_bookable"] == (r["availability_type"] == "clinical")


def test_availability_published_on_rolling_horizon(runner: ProjectRunner) -> None:
    inserts = _all_versions(runner, "provider_availability").filter(pl.col("_op") == "I")
    later = inserts.filter(pl.col("_batch_id") != f"{runner.run.prefix}_20241231")
    assert later.height > 0
    lead = later.select(
        (pl.col("work_date") - pl.col("source_created_at").dt.convert_time_zone(str(TZ)).dt.date())
        .dt.total_days()
        .alias("lead")
    )
    assert set(lead["lead"].to_list()) == {CFG.workforce.availability_horizon_days}


# ---------------------------------------------------------------------------
# time off


def test_time_off_cancels_published_time(runner: ProjectRunner) -> None:
    time_off = _truth(runner, "time_off")
    assert set(time_off["kind"].to_list()) >= {"vacation", "sick"}
    avail = _truth(runner, "provider_availability")
    for t in time_off.to_dicts():
        inside = avail.filter(
            (pl.col("provider_id") == t["provider_id"])
            & pl.col("work_date").is_between(t["start_date"], t["end_date"])
        )
        assert (inside["status"] == "cancelled").all(), t
        reasons = set(inside["cancel_reason"].drop_nulls().to_list())
        assert reasons <= {t["kind"], "sick", "vacation", "training", "separation"}


def test_sick_calls_are_same_day_and_unplanned(runner: ProjectRunner) -> None:
    sick = _truth(runner, "time_off").filter(pl.col("kind") == "sick")
    assert sick.height > 0
    for row in sick.to_dicts():
        assert row["is_planned"] is False
        assert row["start_date"] == row["end_date"] == _local(row["occurred_at"]).date()
        assert _local(row["occurred_at"]).strftime("%H:%M") == "06:15"


# ---------------------------------------------------------------------------
# turnover


def test_resignations_cancel_future_time_and_get_replaced(runner: ProjectRunner) -> None:
    providers = _truth(runner, "provider")
    leavers = providers.filter(pl.col("termination_date").is_not_null())
    assert leavers.height > 0
    primary = _truth(runner, "provider_facility_assignment").filter(pl.col("is_primary"))
    roster = providers.join(primary.select("provider_id", "facility_id"), on="provider_id")
    avail = _truth(runner, "provider_availability")
    for leaver in leavers.join(
        primary.select("provider_id", "facility_id"), on="provider_id"
    ).to_dicts():
        after = avail.filter(
            (pl.col("provider_id") == leaver["provider_id"])
            & (pl.col("work_date") > leaver["termination_date"])
        )
        assert (after["status"] == "cancelled").all()
        assert set(after["cancel_reason"].to_list()) <= {"separation"}
        if leaver["termination_date"] < LAST - timedelta(days=1):
            assert leaver["status"] == "terminated"
        replacements = roster.filter(
            (pl.col("facility_id") == leaver["facility_id"])
            & (pl.col("provider_role") == leaver["provider_role"])
            & (pl.col("hire_date") > leaver["termination_date"])
        )
        hire_known_by = leaver["termination_date"] + timedelta(days=1)
        if hire_known_by + timedelta(days=8) <= LAST:
            assert replacements.height >= 1, leaver


def test_status_matches_hire_and_termination_dates(runner: ProjectRunner) -> None:
    """As of each provider's last version: hired before start, active while employed."""
    providers = _truth(runner, "provider")
    for p in providers.to_dicts():
        as_of = p["source_updated_at"].astimezone(TZ).date()
        if p["termination_date"] is not None and as_of > p["termination_date"]:
            assert p["status"] == "terminated", p
        elif p["hire_date"] <= as_of:
            assert p["status"] == "active", p
        else:
            assert p["status"] == "hired", p
    day0 = _truth(runner, "provider", START - timedelta(days=1))
    started = day0.filter(pl.col("hire_date") < START)
    assert (started["status"] == "active").all()


def test_provider_status_moves_forward_only(runner: ProjectRunner) -> None:
    order = {"hired": 0, "active": 1, "terminated": 2}
    versions = _all_versions(runner, "provider").sort("source_updated_at", "_batch_id")
    for (_pid,), group in versions.group_by("provider_id", maintain_order=True):
        ranks = [order[s] for s in group["status"].to_list()]
        assert ranks == sorted(ranks)


def test_floating_dentists_have_two_locations(runner: ProjectRunner) -> None:
    assignments = _truth(runner, "provider_facility_assignment")
    per_provider = assignments.group_by("provider_id").agg(pl.col("facility_id").n_unique())
    floaters = per_provider.filter(pl.col("facility_id") == 2)["provider_id"].to_list()
    assert floaters, "fixture floats half the dentists"
    templates = _truth(runner, "schedule_template").filter(pl.col("provider_id").is_in(floaters))
    per_weekday = templates.group_by("provider_id", "weekday").len()
    assert (per_weekday["len"] == 1).all()


# ---------------------------------------------------------------------------
# determinism


def test_same_seed_reproduces_availability(runner: ProjectRunner, tmp_path: Path) -> None:
    again = _runner(tmp_path / "again")
    cols = ["provider_availability_id", "provider_id", "start_at", "end_at", "status"]
    a = _truth(runner, "provider_availability").select(cols).sort(cols[0])
    b = _truth(again, "provider_availability").select(cols).sort(cols[0])
    assert a.equals(b)
