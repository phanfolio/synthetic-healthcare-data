"""M6 tests: metric derivability from ground-truth atomic fields.

Every business KPI from the handoff's metric-derivability contract (§12.8) and
the takeover brief's §4 business problems is computed here *directly* from the
materialized ground-truth tables, proving the downstream dbt models have the
atomic fields they need. Where a metric rolls up across facilities or dates,
the test computes additive numerator/denominator components (ratio of sums)
rather than averaging ratios, per handoff §12.8 and WOW #5.

Runs the 20-day small fixture (2025-01-01 .. 2025-01-20) with inflated rates
so every outcome path fires. Delta (DFAC_00000004) opens 2025-01-13, so its
first completed visits, production and collections land after the fixture
window; assertions that require "> 0 for every facility" therefore scope the
strict-positivity check to locations open on the first day of the reporting
period, and only require well-defined (non-negative) ratios elsewhere.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import polars as pl
import pytest

from common.engine.runner import ProjectRunner
from common.engine.truth import materialize
from projects.dental_outpatient.tests.test_org import LAST, START, _runner

TZ = ZoneInfo("America/Chicago")


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    return _runner(tmp_path_factory.mktemp("dental_metrics"))


def _truth(runner: ProjectRunner, entity: str, as_of: date = LAST) -> pl.DataFrame:
    return materialize(runner, as_of, entity)


def _local_date(col: str) -> pl.Expr:
    return pl.col(col).dt.convert_time_zone(str(TZ)).dt.date()


def _metric_frame(frame: pl.DataFrame, metric: str, column: str) -> pl.DataFrame:
    """A long-format (facility_id, metric_code, actual) slice of an actual."""
    return frame.select(
        pl.col("facility_id"),
        pl.col(column).cast(pl.Int64).alias("actual"),
    ).with_columns(pl.lit(metric).alias("metric_code"))


# ---------------------------------------------------------------------------
# front desk and demand


def test_demand_booking_and_front_desk_metrics(runner: ProjectRunner) -> None:
    requests = _truth(runner, "appointment_request")
    appts = _truth(runner, "appointment")

    # Appointment demand by request date and disposition (booked + unmet).
    by_day_disposition = (
        requests.with_columns(_local_date("occurred_at").alias("request_date"))
        .group_by("request_date", "disposition")
        .len()
    )
    assert by_day_disposition.height > 0

    total = requests.height
    booked = requests.filter(pl.col("disposition") == "booked").height
    unmet = requests.filter(pl.col("disposition") == "no_acceptable_slot").height
    assert total > 0 and unmet > 0
    conversion = booked / total  # request-to-booking conversion
    assert 0.5 < conversion < 1.0

    # Days to first available: lead time from the request to the offered slot.
    with_slot = requests.filter(pl.col("first_available_date").is_not_null())
    wait_days = (
        with_slot["first_available_date"]
        - with_slot["occurred_at"].dt.convert_time_zone(str(TZ)).dt.date()
    ).dt.total_days()
    assert with_slot.height > 0
    assert (wait_days >= 0).all()
    assert wait_days.median() >= 0

    # New patients: registrations driven by a request, and completed visits.
    new_patients = requests.filter(pl.col("is_new_patient"))
    new_visits = appts.filter(
        (pl.col("appointment_type") == "new_patient") & (pl.col("status_code") == "CMP")
    )
    assert new_patients.height > 0
    assert new_visits.height > 0


# ---------------------------------------------------------------------------
# visits, no-shows, cancellations


def test_completed_visits_no_show_and_cancellation_metrics(runner: ProjectRunner) -> None:
    encounters = _truth(runner, "encounter")
    appts = _truth(runner, "appointment")

    # Completed visits: one encounter per completed appointment.
    completed = appts.filter(pl.col("status_code") == "CMP")
    assert encounters.height > 0
    assert encounters["encounter_id"].n_unique() == encounters.height
    assert encounters.height == completed["appointment_id"].n_unique()
    assert set(encounters["appointment_id"].to_list()) == set(completed["appointment_id"].to_list())

    # No-show rate on due appointments only: BRK / (CMP + BRK).
    due = appts.filter(pl.col("status_code").is_in(["CMP", "BRK"]))
    assert due.height > 0
    overall = int((due["status_code"] == "BRK").sum()) / due.height
    assert 0.05 < overall < 0.40

    # By facility and weekday as additive components (ratio of sums), so the
    # enterprise figure is sum(BRK) / sum(CMP + BRK) — never a mean of ratios.
    by_facility = due.group_by("facility_id").agg(
        (pl.col("status_code") == "BRK").sum().alias("brk"),
        pl.len().alias("due"),
    )
    facility_rates = by_facility["brk"] / by_facility["due"]
    assert ((facility_rates > 0.05) & (facility_rates < 0.40)).all()
    enterprise = by_facility["brk"].sum() / by_facility["due"].sum()
    assert enterprise == pytest.approx(overall)
    by_weekday = (
        due.with_columns(_local_date("scheduled_start_at").dt.weekday().alias("weekday"))
        .group_by("weekday")
        .agg(
            (pl.col("status_code") == "BRK").sum().alias("brk"),
            pl.len().alias("due"),
        )
    )
    weekday_rates = by_weekday["brk"] / by_weekday["due"]
    assert ((weekday_rates >= 0.0) & (weekday_rates <= 1.0)).all()

    # Cancellation and reschedule rates.
    total_scheduled = appts.height
    cancelled = appts.filter(pl.col("status_code").is_in(["CXP", "CXO"])).height
    rescheduled = appts.filter(pl.col("status_code") == "RSC").height
    cancel_rate = cancelled / total_scheduled
    reschedule_share = rescheduled / (cancelled + rescheduled)
    assert 0.0 < cancel_rate < 1.0
    assert 0.0 < reschedule_share < 1.0


# ---------------------------------------------------------------------------
# capacity, fill, utilization, productivity


def test_capacity_fill_utilization_and_productivity_metrics(runner: ProjectRunner) -> None:
    avail = _truth(runner, "provider_availability").filter(
        pl.col("is_bookable") & (pl.col("status") == "published") & (pl.col("work_date") <= LAST)
    )
    bookable_minutes = int((avail["end_at"] - avail["start_at"]).dt.total_minutes().sum())

    appts = (
        _truth(runner, "appointment")
        .filter(_local_date("scheduled_start_at") <= LAST)
        .with_columns(
            (pl.col("scheduled_end_at") - pl.col("scheduled_start_at"))
            .dt.total_minutes()
            .alias("slot_minutes")
        )
    )
    occupied = appts.filter(pl.col("status_code").is_in(["SCH", "CNF", "ARR", "CMP", "BRK"]))
    completed = appts.filter(pl.col("status_code") == "CMP")
    booked_minutes = int(occupied["slot_minutes"].sum())
    completed_minutes = int(completed["slot_minutes"].sum())

    assert bookable_minutes > 0
    fill_rate = booked_minutes / bookable_minutes  # appointment fill rate
    utilization = completed_minutes / bookable_minutes  # provider utilization
    unused_booked = bookable_minutes - booked_minutes
    unused_completed = bookable_minutes - completed_minutes
    assert 0.0 < utilization <= fill_rate <= 1.0
    assert unused_booked >= 0 and unused_completed >= 0

    # Visits per provider-day.
    provider_days = avail.select("provider_id", "work_date").unique().height
    encounters = _truth(runner, "encounter")
    visits_per_provider_day = encounters.height / provider_days
    assert visits_per_provider_day > 0

    # Production per bookable provider-hour and per operatory.
    pp = _truth(runner, "procedure_performed")
    open_facilities = _truth(runner, "facility").filter(pl.col("status") == "open")
    gross_by_facility = (
        pp.join(encounters.select("encounter_id", "facility_id"), on="encounter_id")
        .group_by("facility_id")
        .agg(pl.col("gross_charge_cents").sum().alias("gross"))
    )
    total_gross = int(pp["gross_charge_cents"].sum())
    assert total_gross / (bookable_minutes / 60) > 0
    assert total_gross / int(open_facilities["operatory_count"].sum()) > 0
    with_operatories = gross_by_facility.join(
        open_facilities.select("facility_id", "operatory_count"), on="facility_id"
    )
    assert (with_operatories["gross"] / with_operatories["operatory_count"] > 0).all()


# ---------------------------------------------------------------------------
# clinical: case acceptance, backlog, procedure mix


def test_clinical_case_acceptance_backlog_and_procedure_mix(runner: ProjectRunner) -> None:
    items = _truth(runner, "treatment_plan_item")
    decided = items.filter(
        pl.col("status").is_in(["accepted", "declined", "scheduled", "completed"])
    )
    accepted = items.filter(pl.col("status").is_in(["accepted", "scheduled", "completed"]))
    assert decided.height > 0

    item_acceptance = accepted.height / decided.height
    dollar_acceptance = accepted["estimated_fee_cents"].sum() / decided["estimated_fee_cents"].sum()
    assert 0.2 < item_acceptance < 0.95
    assert 0.2 < dollar_acceptance < 0.95

    # Unscheduled treatment backlog ($): accepted but not yet booked.
    backlog = items.filter(
        (pl.col("status") == "accepted") & (pl.col("scheduled_appointment_id").is_null())
    )
    assert backlog.height > 0
    assert backlog["estimated_fee_cents"].sum() > 0

    # Procedure mix: performed lines joined to their service category.
    pp = _truth(runner, "procedure_performed")
    procedures = _truth(runner, "procedure").select("procedure_id", "category")
    mix = pp.join(procedures, on="procedure_id")
    by_category = mix.group_by("category").agg(
        pl.len().alias("lines"), pl.col("gross_charge_cents").sum().alias("gross")
    )
    positive = by_category.filter((pl.col("lines") > 0) & (pl.col("gross") > 0))
    assert {"diagnostic", "preventive", "restorative"} <= set(positive["category"].to_list())
    assert positive.height >= 5
    shares = by_category.with_columns((pl.col("gross") / by_category["gross"].sum()).alias("share"))
    assert shares["share"].sum() == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# retention, recall, repeat visits


def test_retention_recall_and_repeat_visit_metrics(runner: ProjectRunner) -> None:
    recalls = _truth(runner, "recall")
    due = recalls.filter(pl.col("due_date") <= LAST)
    assert due.height > 0

    status_counts = due.group_by("status").len()
    counts = dict(zip(status_counts["status"], status_counts["len"], strict=True))
    completed = counts.get("completed", 0)
    lapsed = counts.get("lapsed", 0)
    pending = counts.get("pending", 0)
    scheduled = counts.get("scheduled", 0)
    denominator = completed + lapsed + pending + scheduled
    follow_up_rate = completed / denominator
    assert 0.0 < follow_up_rate < 1.0
    assert lapsed > 0

    # Repeat visit rate: patients with at least two completed encounters.
    encounters = _truth(runner, "encounter")
    repeat_patients = encounters.group_by("patient_id").len().filter(pl.col("len") >= 2)
    assert repeat_patients.height > 0

    # A completed recall visit that spawned a new recall is another return signal.
    chained = recalls.filter(pl.col("origin_appointment_id").is_not_null())
    assert chained.height > 0


# ---------------------------------------------------------------------------
# revenue cycle, targets, growth


def test_revenue_cycle_targets_and_growth_metrics(runner: ProjectRunner) -> None:
    pp = _truth(runner, "procedure_performed")
    encounters = _truth(runner, "encounter")
    requests = _truth(runner, "appointment_request")
    payments = _truth(runner, "payment")
    refunds = _truth(runner, "refund")
    allocs = _truth(runner, "payment_allocation")
    adjustments = _truth(runner, "adjustment")
    claims = _truth(runner, "claim")
    facilities = _truth(runner, "facility")
    payers = _truth(runner, "payer")
    patients = _truth(runner, "patient")

    # Gross charges (production) by service date and facility.
    gross = pp.join(encounters.select("encounter_id", "facility_id"), on="encounter_id")
    gross_by_day_facility = gross.group_by("service_date", "facility_id").agg(
        pl.col("gross_charge_cents").sum().alias("gross")
    )
    total_gross = int(pp["gross_charge_cents"].sum())
    assert gross_by_day_facility.height > 0
    assert total_gross > 0

    # Contractual write-offs by payer financial class.
    contractual = (
        adjustments.filter(pl.col("adjustment_type") == "contractual")
        .join(pp.select("procedure_performed_id", "encounter_id"), on="procedure_performed_id")
        .join(encounters.select("encounter_id", "patient_id"), on="encounter_id")
        .join(patients.select("patient_id", "payer_id"), on="patient_id")
        .join(payers.select("payer_id", "financial_class"), on="payer_id")
    )
    writeoffs = contractual.group_by("financial_class").agg(
        pl.col("amount_cents").sum().alias("total")
    )
    writeoffs_by_class = dict(zip(writeoffs["financial_class"], writeoffs["total"], strict=True))
    assert writeoffs_by_class["PPO"] > 0
    assert writeoffs_by_class["DHMO"] > 0
    assert writeoffs_by_class["MCD"] > 0
    assert writeoffs_by_class.get("CASH", 0) == 0

    # Net collections = payments - refunds, computed by posting period.
    net_collections = int(payments["amount_cents"].sum()) - int(refunds["amount_cents"].sum())
    assert net_collections > 0
    assert net_collections < total_gross
    net_by_period = (
        payments.with_columns(_local_date("posted_at").alias("period"))
        .group_by("period")
        .agg(pl.col("amount_cents").sum().alias("payments"))
        .join(
            refunds.with_columns(_local_date("posted_at").alias("period"))
            .group_by("period")
            .agg(pl.col("amount_cents").sum().alias("refunds")),
            on="period",
            how="full",
            coalesce=True,
        )
        .with_columns(pl.col("payments").fill_null(0), pl.col("refunds").fill_null(0))
        .with_columns((pl.col("payments") - pl.col("refunds")).alias("net_collections"))
    )
    assert int(net_by_period["net_collections"].sum()) == net_collections

    # Open balance and A/R aging: per line gross - adj - alloc, bucketed by age.
    adj_sum = adjustments.group_by("procedure_performed_id").agg(
        pl.col("amount_cents").sum().alias("adj")
    )
    alloc_sum = allocs.group_by("procedure_performed_id").agg(
        pl.col("amount_cents").sum().alias("alloc")
    )
    ledger = (
        pp.select("procedure_performed_id", "gross_charge_cents", "service_date")
        .join(adj_sum, on="procedure_performed_id", how="left")
        .join(alloc_sum, on="procedure_performed_id", how="left")
        .with_columns(pl.col("adj").fill_null(0), pl.col("alloc").fill_null(0))
        .with_columns(
            (pl.col("gross_charge_cents") - pl.col("adj") - pl.col("alloc")).alias("open_balance"),
            ((LAST - pl.col("service_date")).dt.total_days()).alias("age_days"),
        )
    )
    assert ledger["open_balance"].sum() > 0
    assert (ledger["open_balance"] >= 0).all()
    aging = ledger.group_by("age_days").agg(pl.col("open_balance").sum().alias("open"))
    assert aging["open"].sum() == pytest.approx(float(ledger["open_balance"].sum()))

    # Payer lag: adjudication delay on adjudicated claims by financial class.
    adjudicated = claims.filter(pl.col("adjudicated_at").is_not_null())
    assert adjudicated.height > 0
    lag = (adjudicated["adjudicated_at"] - adjudicated["submitted_at"]).dt.total_seconds()
    assert (lag > 0).all()
    lag_by_class = (
        adjudicated.join(payers.select("payer_id", "financial_class"), on="payer_id")
        .group_by("financial_class")
        .agg(
            ((pl.col("adjudicated_at") - pl.col("submitted_at")).dt.total_seconds() / 3600)
            .mean()
            .alias("mean_hours")
        )
    )
    assert (lag_by_class["mean_hours"] > 0).all()

    # Target attainment: facility actuals vs the January 2025 budget.
    targets = _truth(runner, "location_target").filter(pl.col("period_start") == date(2025, 1, 1))
    assert targets.height > 0
    assert (targets["target_value"] > 0).all()

    gross_actual = gross.group_by("facility_id").agg(
        pl.col("gross_charge_cents").sum().alias("gross_production")
    )
    visits_actual = encounters.group_by("facility_id").len().rename({"len": "completed_visits"})
    new_actual = (
        requests.filter(pl.col("is_new_patient"))
        .group_by("facility_id")
        .len()
        .rename({"len": "new_patients"})
    )
    pp_fid = pp.join(encounters.select("encounter_id", "facility_id"), on="encounter_id").select(
        "procedure_performed_id", "facility_id"
    )
    alloc_fid = allocs.join(pp_fid, on="procedure_performed_id")
    collected = alloc_fid.group_by("facility_id").agg(
        pl.col("amount_cents").sum().alias("collected")
    )
    pay_fid = alloc_fid.select("payment_id", "facility_id").unique()
    refunded = (
        refunds.join(pay_fid, on="payment_id")
        .group_by("facility_id")
        .agg(pl.col("amount_cents").sum().alias("refunded"))
    )
    net_actual = (
        collected.join(refunded, on="facility_id", how="full", coalesce=True)
        .with_columns(pl.col("collected").fill_null(0), pl.col("refunded").fill_null(0))
        .with_columns((pl.col("collected") - pl.col("refunded")).alias("net_collections"))
        .select("facility_id", "net_collections")
    )
    actual_long = pl.concat(
        [
            _metric_frame(gross_actual, "gross_production", "gross_production"),
            _metric_frame(net_actual, "net_collections", "net_collections"),
            _metric_frame(visits_actual, "completed_visits", "completed_visits"),
            _metric_frame(new_actual, "new_patients", "new_patients"),
        ]
    )
    attainment = targets.join(
        actual_long, on=["facility_id", "metric_code"], how="left"
    ).with_columns((pl.col("actual").fill_null(0) / pl.col("target_value")).alias("attainment"))
    assert attainment.height == targets.height
    assert (attainment["attainment"] >= 0).all()
    # A location that just opened mid-period has not yet realized visits,
    # production or collections; mature locations must attain positively.
    mature_ids = facilities.filter(
        (pl.col("status") == "open") & (pl.col("opening_date") <= date(2025, 1, 1))
    )["facility_id"].to_list()
    assert (attainment.filter(pl.col("facility_id").is_in(mature_ids))["attainment"] > 0).all()

    # Period-over-period (week-over-week) growth on visits and production.
    def _week_visits(start: date) -> int:
        return encounters.filter(
            _local_date("checked_out_at").is_between(start, start + timedelta(days=6))
        ).height

    def _week_gross(start: date) -> int:
        return int(
            pp.filter(pl.col("service_date").is_between(start, start + timedelta(days=6)))[
                "gross_charge_cents"
            ].sum()
        )

    week1_visits, week2_visits = _week_visits(START), _week_visits(START + timedelta(days=7))
    week1_gross, week2_gross = _week_gross(START), _week_gross(START + timedelta(days=7))
    assert week1_visits > 0 and week1_gross > 0
    growth_visits = (week2_visits - week1_visits) / week1_visits
    growth_gross = (week2_gross - week1_gross) / week1_gross
    assert math.isfinite(growth_visits)
    assert math.isfinite(growth_gross)
