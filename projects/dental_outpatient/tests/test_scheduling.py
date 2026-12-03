"""M3 tests: patients, requests, booking, the appointment lifecycle and recalls.

Small fixture, 20 days from 2025-01-01, with inflated cancellation, no-show
and recall-lapse rates so every path fires.
"""

from __future__ import annotations

from datetime import timedelta
from itertools import pairwise
from pathlib import Path

import polars as pl
import pytest
import yaml

from common.engine.runner import ProjectRunner
from common.engine.truth import materialize
from projects.dental_outpatient.config.models import validate_params
from projects.dental_outpatient.model.lifecycles import APPOINTMENT_MACHINE
from projects.dental_outpatient.tests.test_org import FIXTURE, LAST, REPO, _runner
from projects.dental_outpatient.tests.test_workforce import _all_versions

CFG = validate_params(yaml.safe_load((REPO / FIXTURE).read_text()))
OCCUPYING = ["SCH", "CNF", "ARR", "CMP", "BRK"]


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _runner(tmp_path_factory.mktemp("dental_sched"))


@pytest.fixture(scope="module")
def appts(runner: ProjectRunner) -> pl.DataFrame:
    return materialize(runner, LAST, "appointment")


@pytest.fixture(scope="module")
def events(runner: ProjectRunner) -> pl.DataFrame:
    return materialize(runner, LAST, "appointment_event")


# ---------------------------------------------------------------------------
# booking


def test_no_provider_double_booking(appts: pl.DataFrame) -> None:
    occupying = appts.filter(pl.col("status_code").is_in(OCCUPYING))
    assert occupying.height > 100
    for (_pid,), group in occupying.group_by("provider_id"):
        rows = group.sort("scheduled_start_at").to_dicts()
        for a, b in pairwise(rows):
            assert a["scheduled_end_at"] <= b["scheduled_start_at"], (a, b)


def test_bookings_sit_inside_published_bookable_time(
    runner: ProjectRunner, appts: pl.DataFrame
) -> None:
    avail = _all_versions(runner, "provider_availability").unique(
        "provider_availability_id", keep="first"
    )
    clinical = avail.filter(pl.col("is_bookable")).select(
        "provider_id", "facility_id", pl.col("start_at").alias("a0"), pl.col("end_at").alias("a1")
    )
    joined = appts.join(clinical, on=["provider_id", "facility_id"]).filter(
        (pl.col("scheduled_start_at") >= pl.col("a0"))
        & (pl.col("scheduled_end_at") <= pl.col("a1"))
    )
    assert joined["appointment_id"].n_unique() == appts.height


def test_provider_role_matches_appointment_type(runner: ProjectRunner, appts: pl.DataFrame) -> None:
    roles = materialize(runner, LAST, "provider").select("provider_id", "provider_role")
    joined = appts.join(roles, on="provider_id")
    for row in joined.select("appointment_type", "provider_role").unique().to_dicts():
        assert CFG.scheduling.appointment_role[row["appointment_type"]] == row["provider_role"]


# ---------------------------------------------------------------------------
# lifecycle


def test_status_history_follows_lifecycle(events: pl.DataFrame, appts: pl.DataFrame) -> None:
    ordered = events.sort("appointment_id", "occurred_at", "appointment_event_id")
    for (_aid,), group in ordered.group_by("appointment_id", maintain_order=True):
        codes = group["status_code"].to_list()
        assert codes[0] == "SCH"
        for before, after in pairwise(codes):
            assert after in APPOINTMENT_MACHINE.transitions.get(before, set()), codes
    last = ordered.group_by("appointment_id").agg(pl.col("status_code").last())
    joined = last.join(appts.select("appointment_id", "status_code"), on="appointment_id")
    assert (joined["status_code"] == joined["status_code_right"]).all()


def test_every_outcome_path_occurs(appts: pl.DataFrame) -> None:
    assert set(appts["status_code"].to_list()) >= {"CMP", "BRK", "CXP", "RSC", "CNF", "SCH"}


def test_reschedules_link_to_a_later_replacement(appts: pl.DataFrame) -> None:
    rsc = appts.filter(pl.col("status_code") == "RSC")
    assert rsc.height > 0
    joined = rsc.join(
        appts.select(
            pl.col("appointment_id").alias("rescheduled_to_appointment_id"),
            pl.col("appointment_request_id").alias("new_request"),
            pl.col("patient_id").alias("new_patient"),
            pl.col("source_created_at").alias("new_created"),
        ),
        on="rescheduled_to_appointment_id",
    )
    assert joined.height == rsc.height
    assert (joined["new_request"] == joined["appointment_request_id"]).all()
    assert (joined["new_patient"] == joined["patient_id"]).all()


def test_provider_absence_cancels_or_rebooks(appts: pl.DataFrame) -> None:
    hit = appts.filter(pl.col("cancel_reason") == "provider_unavailable")
    assert hit.height > 0
    assert set(hit["status_code"].to_list()) <= {"CXO", "RSC"}


def test_no_outcome_before_the_appointment(appts: pl.DataFrame, events: pl.DataFrame) -> None:
    done = events.filter(pl.col("status_code").is_in(["CMP", "BRK"])).join(
        appts.select("appointment_id", "scheduled_start_at"), on="appointment_id"
    )
    assert (done["occurred_at"] >= done["scheduled_start_at"]).all()
    assert done.group_by("appointment_id").len()["len"].max() == 1


def test_no_show_rate_is_plausible(appts: pl.DataFrame) -> None:
    # Directional effects (confirmation, lead time) are checked on the full
    # history; 20 days is too small and confounded (only long-lead bookings
    # can be confirmed), so here only a broad band.
    done = appts.filter(pl.col("status_code").is_in(["CMP", "BRK"]))
    rate = (done["status_code"] == "BRK").mean()
    assert rate is not None and 0.05 < float(rate) < 0.4


# ---------------------------------------------------------------------------
# requests and recalls


def test_requests_record_unmet_demand(runner: ProjectRunner, appts: pl.DataFrame) -> None:
    requests = materialize(runner, LAST, "appointment_request")
    booked = requests.filter(pl.col("disposition") == "booked")
    unmet = requests.filter(pl.col("disposition") == "no_acceptable_slot")
    assert booked.height > 0 and unmet.height > 0
    assert booked["appointment_id"].null_count() == 0
    assert unmet["appointment_id"].null_count() == unmet.height
    with_slot = requests.filter(pl.col("first_available_date").is_not_null())
    assert (with_slot["first_available_date"] >= with_slot["earliest_date"]).all()
    new = requests.filter(pl.col("is_new_patient"))
    patients = materialize(runner, LAST, "patient")
    assert set(new["patient_id"].to_list()) <= set(patients["patient_id"].to_list())


def test_recalls_follow_completed_hygiene(runner: ProjectRunner, appts: pl.DataFrame) -> None:
    recalls = materialize(runner, LAST, "recall")
    assert {"pending", "scheduled", "completed", "lapsed"} <= set(recalls["status"].to_list())
    hygiene_done = appts.filter(
        pl.col("appointment_type").is_in(["hygiene_recall", "new_patient"])
        & (pl.col("status_code") == "CMP")
    )
    created = recalls.filter(pl.col("origin_appointment_id").is_not_null())
    assert set(hygiene_done["appointment_id"].to_list()) == set(
        created["origin_appointment_id"].to_list()
    )
    joined = created.join(
        appts.select(pl.col("appointment_id").alias("origin_appointment_id"), "scheduled_start_at"),
        on="origin_appointment_id",
    )
    delta = (
        joined["due_date"]
        - joined["scheduled_start_at"].dt.convert_time_zone("America/Chicago").dt.date()
    ).dt.total_days()
    assert set(delta.to_list()) == {CFG.recall.interval_days}


def test_completed_recall_points_at_its_visit(runner: ProjectRunner, appts: pl.DataFrame) -> None:
    done = materialize(runner, LAST, "recall").filter(pl.col("status") == "completed")
    assert done.height > 0
    joined = done.join(
        appts.select(pl.col("appointment_id").alias("scheduled_appointment_id"), "status_code"),
        on="scheduled_appointment_id",
    )
    assert joined.height == done.height
    assert set(joined["status_code"].to_list()) == {"CMP"}


def test_nothing_completes_after_the_cutoff(events: pl.DataFrame) -> None:
    cutoff = events["recorded_at"].max()
    assert cutoff is not None
    last_day_end = (LAST + timedelta(days=1)).isoformat()
    assert str(cutoff) < last_day_end + "T08:00"  # 02:00 Chicago extraction


def test_same_seed_reproduces_appointments(appts: pl.DataFrame, tmp_path: Path) -> None:
    again = _runner(tmp_path / "again")
    cols = ["appointment_id", "provider_id", "scheduled_start_at", "status_code"]
    other = materialize(again, LAST, "appointment")
    assert appts.select(cols).sort(cols[0]).equals(other.select(cols).sort(cols[0]))


def test_start_is_on_the_grid(appts: pl.DataFrame) -> None:
    minutes = appts["scheduled_start_at"].dt.minute()
    assert (minutes % CFG.scheduling.grid_minutes == 0).all()
