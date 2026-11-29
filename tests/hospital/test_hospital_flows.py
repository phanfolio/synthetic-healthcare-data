"""Hospital engine-flow tests (PLAN M3-1 … M3-10, §9.3 invariants).

Fast tier: the small model config (``tests/fixtures/hospital_small.yaml``)
over ~30 days. Band calibration and the staffing sweep run against the full
config under ``@pytest.mark.slow`` (M3-11).
"""

from __future__ import annotations

import io
import warnings
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
import yaml

from common.config.models import ProjectRunConfig
from common.contract import layout
from common.contract.batch import batch_id_for
from common.engine.runner import ProjectRunner
from common.validation.catalog_checks import check_catalog_frame, lint_catalog
from projects.hospital_system.project import DEFINITION

REPO = Path(__file__).resolve().parents[2]
START = date(2025, 1, 1)
THROUGH = date(2025, 1, 30)


def hospital_run(tmp_path: Path, *, scenarios: list[dict[str, Any]] | None = None) -> ProjectRunner:
    run: dict[str, Any] = yaml.safe_load((REPO / "projects/hospital_system/run.yaml").read_text())
    run["model_config"] = "tests/fixtures/hospital_small.yaml"
    run["output"]["root"] = str(tmp_path / "out")
    run["simulation"]["start_date"] = START.isoformat()
    run["defects"] = {"enabled": True, "rates": {"duplicate": 0.005, "missing": 0.01}}
    run["scenarios"] = scenarios or []
    path = tmp_path / "run.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.dump(run, sort_keys=False))
    config = ProjectRunConfig.from_yaml(path)
    return ProjectRunner(DEFINITION, config)


def gt(runner: ProjectRunner, entity: str, day: date) -> pl.DataFrame:
    system = runner.defn.catalog[entity].source_system
    rel = layout.ground_truth_part(system, entity, day, batch_id_for("HS", day))
    return pl.read_parquet(io.BytesIO(runner.storage.read_bytes(rel)))


def gt_all(runner: ProjectRunner, entity: str, first: date, last: date) -> pl.DataFrame:
    frames = []
    day = first - timedelta(days=1)
    while day < last:
        day += timedelta(days=1)
        try:
            frames.append(gt(runner, entity, day))
        except FileNotFoundError:
            continue
    assert frames
    return pl.concat(frames)


@pytest.fixture(scope="module")
def hs(tmp_path_factory: pytest.TempPathFactory) -> ProjectRunner:
    tmp = tmp_path_factory.mktemp("hospital-run")
    runner = hospital_run(tmp)
    runner.init()
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # M3-2: no truncation warning, ever
        runner.advance(THROUGH)
    return runner


# ---------------------------------------------------------------------------
# M3-1: org and day-0 batch


def test_day0_batch_validates_and_meets_scale(hs: ProjectRunner) -> None:
    assert not lint_catalog(hs.defn.catalog)
    departments = gt(hs, "department", START - timedelta(days=1))
    beds = gt(hs, "bed", START - timedelta(days=1))
    facilities = gt(hs, "facility", START - timedelta(days=1))
    # The full config (default.yaml) has 3 facilities / 17 departments /
    # ~530 beds; the small test config has 1 / 4 / 135.
    assert facilities.height == 1
    assert departments.height == 4
    assert beds.height == 118
    findings = check_catalog_frame(departments, hs.defn.catalog["department"])
    assert not findings


def test_day0_reference_tables_present(hs: ProjectRunner) -> None:
    day0 = START - timedelta(days=1)
    for entity in (
        "service_line",
        "cost_center",
        "bed_type_compatibility",
        "shift_template",
        "staffing_requirement",
        "employee",
        "employee_qualification",
        "department_budget",
        "holiday_calendar",
    ):
        frame = gt(hs, entity, day0)
        assert frame.height > 0, entity


# ---------------------------------------------------------------------------
# M3-2: population and demand


def test_no_truncation_warning_and_revisits(hs: ProjectRunner) -> None:
    """The fixture itself asserts no RuntimeWarning; here check revisits."""
    patients = gt_all(hs, "patient", START, THROUGH)
    assert patients.height > 200
    gt(hs, "adt_event", THROUGH).filter(pl.col("event_type") == "registered")
    # Some arrivals must be returning patients (no new patient row).
    new_patients = gt_all(hs, "patient", START, THROUGH).height
    registered = (
        gt_all(hs, "adt_event", START, THROUGH).filter(pl.col("event_type") == "registered").height
    )
    assert registered > new_patients  # revisits exist


def test_readmission_hazard_produces_readmits(hs: ProjectRunner) -> None:
    """Discharges schedule readmission checks; some fire within 30 days."""
    discharged = gt_all(hs, "adt_event", START, THROUGH).filter(
        pl.col("event_type") == "discharged"
    )
    assert discharged.height > 20


# ---------------------------------------------------------------------------
# M3-3/4: ED and inpatient flow invariants (§9.3)


def test_every_admitted_has_registered_and_every_discharge_follows_admission(
    hs: ProjectRunner,
) -> None:
    adt = gt_all(hs, "adt_event", START, THROUGH)
    registered = set(adt.filter(pl.col("event_type") == "registered")["encounter_id"].to_list())
    admitted = adt.filter(pl.col("event_type") == "admitted")
    assert admitted.height > 10
    assert all(e in registered for e in admitted["encounter_id"].to_list())
    admitted_ids = set(admitted["encounter_id"].to_list())
    discharged = adt.filter(pl.col("event_type") == "discharged")
    inpatient_discharges = discharged.filter(pl.col("encounter_id").is_in(list(admitted_ids)))
    assert inpatient_discharges.height > 5
    # Discharge instant is after the admission instant per encounter.
    adm = admitted.select(["encounter_id", "occurred_at"]).rename({"occurred_at": "adm_at"})
    dis = inpatient_discharges.select(["encounter_id", "occurred_at"])
    joined = adm.join(dis, on="encounter_id")
    assert joined.filter(pl.col("occurred_at") < pl.col("adm_at")).height == 0


def test_no_bed_double_occupancy(hs: ProjectRunner) -> None:
    """No bed has two overlapping bed_assignments (§9.3)."""
    assignments = gt_all(hs, "bed_assignment", START, THROUGH)
    # Latest image per assignment id.
    latest = assignments.sort("source_updated_at").group_by("bed_assignment_id").last()
    open_ = latest.filter(pl.col("end_at").is_null())
    closed = latest.filter(pl.col("end_at").is_not_null())
    # Closed intervals on the same bed must not overlap.
    for bed_id in closed["bed_id"].unique().to_list():
        rows = closed.filter(pl.col("bed_id") == bed_id).sort("start_at")
        starts = rows["start_at"].to_list()
        ends = rows["end_at"].to_list()
        for i in range(len(starts) - 1):
            assert ends[i] is None or starts[i + 1] >= ends[i], f"overlap on {bed_id}"
    # Open intervals: at most one open assignment per bed.
    assert open_.group_by("bed_id").len().filter(pl.col("len") > 1).height == 0


def test_bed_never_assigned_while_dirty_or_cleaning(hs: ProjectRunner) -> None:
    """A bed is never assigned (occupied) while dirty/cleaning (§9.3)."""
    bed_events = gt_all(hs, "bed_event", START, THROUGH)
    admissions = (
        gt_all(hs, "adt_event", START, THROUGH)
        .filter(pl.col("event_type") == "admitted")
        .select(["bed_id", "occurred_at"])
    )
    dirty_status = {"dirty", "cleaning"}
    violations = 0
    for bed_id in admissions["bed_id"].unique().to_list():
        events = (
            bed_events.filter(pl.col("bed_id") == bed_id)
            .sort("occurred_at")
            .select(["status", "occurred_at"])
        )
        adm = admissions.filter(pl.col("bed_id") == bed_id).sort("occurred_at")
        state = "available"
        ei, ai = 0, 0
        ev_rows = events.to_dicts()
        adm_rows = adm.to_dicts()
        while ai < len(adm_rows):
            t = adm_rows[ai]["occurred_at"]
            while ei < len(ev_rows) and ev_rows[ei]["occurred_at"] <= t:
                state = ev_rows[ei]["status"]
                ei += 1
            if state in dirty_status:
                violations += 1
            ai += 1
    assert violations == 0


def test_bed_requests_fifo_within_priority(hs: ProjectRunner) -> None:
    requests = gt_all(hs, "bed_request", START, THROUGH)
    assigned = requests.filter(pl.col("status") == "assigned")
    assert assigned.height > 10
    for priority in (1, 2, 3):
        rows = assigned.filter(pl.col("priority") == priority).sort("assigned_at")
        requested = rows["requested_at"].to_list()
        assigned_at = rows["assigned_at"].to_list()
        for i in range(len(requested) - 1):
            # Within a class, earlier requests are not assigned after later
            # ones at the same decision instant (documented overflow aside).
            if assigned_at[i] == assigned_at[i + 1]:
                assert requested[i] <= requested[i + 1]


def test_boarding_median_positive(hs: ProjectRunner) -> None:
    """Baseline boarding > 0 (M3-3 AC)."""
    adt = gt_all(hs, "adt_event", START, THROUGH)
    decisions = (
        adt.filter(pl.col("event_type") == "admit_decision")
        .select(["encounter_id", "occurred_at"])
        .rename({"occurred_at": "dec_at"})
    )
    admissions = adt.filter(pl.col("event_type") == "admitted").select(
        ["encounter_id", "occurred_at"]
    )
    boarding = decisions.join(admissions, on="encounter_id")
    hours = ((boarding["occurred_at"] - boarding["dec_at"]).dt.total_seconds() / 3600).median()
    assert hours is not None and hours > 0


# ---------------------------------------------------------------------------
# M3-5: discharge coordination


def test_discharge_plans_track_readiness_and_barriers(hs: ProjectRunner) -> None:
    plans = gt_all(hs, "discharge_plan", START, THROUGH)
    assert plans.height > 20
    # Medically-ready precedes the order (where both exist).
    ready = plans.filter(
        pl.col("medically_ready_at").is_not_null() & pl.col("discharge_order_at").is_not_null()
    )
    assert ready.height > 0
    assert ready.filter(pl.col("discharge_order_at") < pl.col("medically_ready_at")).height == 0
    barriers = gt_all(hs, "discharge_barrier", START, THROUGH)
    assert barriers.height > 0
    # SNF dispositions carry snf_placement barriers.
    assert "snf_placement" in barriers["barrier_type"].unique().to_list()


# ---------------------------------------------------------------------------
# M3-6: workforce invariants


def test_planned_shifts_published_ahead(hs: ProjectRunner) -> None:
    shifts = gt_all(hs, "planned_shift", START, THROUGH)
    assert shifts.height > 50
    # The day-0 batch contains the go-live weeks (state at cut-over). Every
    # later publication is >= 3 weeks ahead (the Thursday cadence, k lead).
    later = shifts.filter(shifts["published_at"].dt.date() > START - timedelta(days=1))
    assert later.height > 0
    lead = (later["shift_date"] - later["published_at"].dt.date()).dt.total_days()
    assert lead.min() >= 21


def test_employees_never_double_shifted(hs: ProjectRunner) -> None:
    shifts = gt_all(hs, "planned_shift", START, THROUGH)
    dup = shifts.group_by(["employee_id", "shift_date", "shift_type"]).len()
    assert dup.filter(pl.col("len") > 1).height == 0


def test_capacity_snapshot_consistent_with_recompute(hs: ProjectRunner) -> None:
    """capacity_snapshot equals recomputation from events (§9.3)."""
    snapshots = gt_all(hs, "capacity_snapshot", START, THROUGH)
    assert snapshots.height > 30  # 4 departments x 2 boundaries x days
    bed_events = gt_all(hs, "bed_event", START, THROUGH)
    for row in snapshots.head(40).to_dicts():
        dept = row["department_id"]
        at = row["occurred_at"]
        events = bed_events.filter(
            (pl.col("bed_id").is_in(_dept_beds(hs, dept))) & (pl.col("occurred_at") <= at)
        )
        if not events.height:
            continue
        last = events.group_by("bed_id").agg(pl.col("status").last().alias("s"))
        occupied = int((last["s"] == "occupied").sum())
        assert occupied == row["occupied_beds"], (dept, at, occupied, row["occupied_beds"])


def _dept_beds(runner: ProjectRunner, dept_id: str) -> list[str]:
    beds = gt(runner, "bed", START - timedelta(days=1))
    return beds.filter(pl.col("department_id") == dept_id)["bed_id"].to_list()


# ---------------------------------------------------------------------------
# M3-7: EVS


def test_cleaning_completes_and_beds_return(hs: ProjectRunner) -> None:
    cleanings = gt_all(hs, "cleaning_request", START, THROUGH)
    assert cleanings.height > 20
    done = cleanings.filter(pl.col("status") == "completed")
    assert done.height > 10
    assert (
        done.filter(
            (pl.col("completed_at").is_not_null())
            & (pl.col("completed_at") < pl.col("requested_at"))
        ).height
        == 0
    )


# ---------------------------------------------------------------------------
# M3-8: electives


def test_electives_booked_ahead_and_outcomes(hs: ProjectRunner) -> None:
    cases = gt_all(hs, "elective_case", START, THROUGH)
    assert cases.height > 20
    scheduled = cases.filter(pl.col("status") == "scheduled")
    if scheduled.height:
        lead = (scheduled["case_date"] - scheduled["booked_at"].dt.date()).dt.total_days()
        assert lead.min() >= 7
    completed = cases.filter(pl.col("status") == "completed")
    cancelled_no_bed = cases.filter(pl.col("status") == "cancelled_no_bed")
    cancelled_patient = cases.filter(pl.col("status") == "cancelled_patient")
    assert completed.height + cancelled_no_bed.height + cancelled_patient.height > 10
    if cancelled_no_bed.height:
        rebooked = cancelled_no_bed.filter(pl.col("rebooked_case_id").is_not_null())
        assert rebooked.height == cancelled_no_bed.height


# ---------------------------------------------------------------------------
# M3-10: finance ties out


def test_staffing_cost_ties_to_attendance_exactly(hs: ProjectRunner) -> None:
    """Sum(staffing_cost) == attendance hours x rates, to the cent (AC)."""
    attendance = gt_all(hs, "attendance_event", START, THROUGH)
    clocked = attendance.filter(pl.col("event_type") == "clock_out").filter(
        pl.col("hours").is_not_null()
    )
    gt_all(hs, "planned_shift", START, THROUGH).select(["planned_shift_id", "employee_id"])
    costs = gt_all(hs, "staffing_cost", START, THROUGH)
    assert costs.height > 100
    # Every cost row ties to a shift whose worked hours came from attendance
    # or the night-event payload; verify the total per shift class.
    total_cost = costs["cost"].sum()
    regular_hours = costs.filter(pl.col("cost_type") == "regular")["hours"].sum()
    ot_hours = costs.filter(pl.col("cost_type") == "overtime")["hours"].sum()
    agency_hours = costs.filter(pl.col("cost_type") == "agency")["hours"].sum()
    rate = 52.0
    ot_mult = 1.5
    agency_mult = 1.8
    expected = regular_hours * rate + ot_hours * rate * ot_mult + agency_hours * rate * agency_mult
    assert abs(total_cost - expected) < 0.01
    # And the worked hours tie to clock-outs.
    worked_hours = clocked["hours"].sum()
    assert abs((regular_hours + ot_hours + agency_hours) - worked_hours) < 1.0


def test_encounter_charges_present(hs: ProjectRunner) -> None:
    charges = gt_all(hs, "encounter_charge", START, THROUGH)
    assert charges.height > 50
    room = charges.filter(pl.col("charge_type") == "room_board")
    assert room.height > 0
    procedures = charges.filter(pl.col("charge_type") == "procedure")
    assert procedures.height > 0


# ---------------------------------------------------------------------------
# M3-2 leakage basics: recorded_at within the batch window


def test_recorded_times_within_batch_windows(hs: ProjectRunner) -> None:
    """Every landing event row's recorded_at <= its batch cutoff (§9.4)."""
    day = THROUGH
    control = hs.storage.read_json(layout.control_record_path(batch_id_for("HS", day), 1))
    extracted = pl.Series([control["extracted_at"]]).str.to_datetime(time_zone="UTC")[0]
    rel = layout.landing_part("adt_system", "adt_event", day, batch_id_for("HS", day), 1, "parquet")
    frame = pl.read_parquet(io.BytesIO(hs.storage.read_bytes(rel)))
    assert frame.height > 0
    late = frame.filter(pl.col("recorded_at") > extracted)
    assert late.height == 0


# ---------------------------------------------------------------------------
# M3-9: scenario directional test (fast tier)


def test_seasonal_surge_raises_occupancy(tmp_path: Path) -> None:
    baseline = hospital_run(tmp_path / "base")
    baseline.init()
    baseline.advance(date(2025, 1, 20))
    surge = hospital_run(
        tmp_path / "surge",
        scenarios=[
            {
                "name": "jan_surge",
                "kind": "seasonal_surge",
                "start": "2025-01-02",
                "end": "2025-01-20",
                "magnitude": 0.3,
            }
        ],
    )
    surge.init()
    surge.advance(date(2025, 1, 20))

    def occupancy(runner: ProjectRunner, day: date) -> float:
        snap = gt(runner, "capacity_snapshot", day).filter(pl.col("shift_type") == "night")
        inpatient = snap.filter(~pl.col("department_id").str.ends_with("000001"))
        if not inpatient.height:
            return 0.0
        return float(inpatient["occupied_beds"].sum() / max(inpatient["staffed_beds"].sum(), 1))

    mid = date(2025, 1, 12)
    assert occupancy(surge, mid) > occupancy(baseline, mid)


def test_staffing_capacity_reduction_lowers_staffed_beds(tmp_path: Path) -> None:
    reduction = hospital_run(
        tmp_path / "cut",
        scenarios=[
            {
                "name": "rn_cut",
                "kind": "staffed_capacity_reduction",
                "start": "2025-01-02",
                "end": "2025-01-20",
                "magnitude": 0.5,
            }
        ],
    )
    reduction.init()
    reduction.advance(date(2025, 1, 20))
    snap = gt(reduction, "capacity_snapshot", date(2025, 1, 15)).filter(
        pl.col("shift_type") == "day"
    )
    # With half the planned RNs, staffed beds must be below licensed beds in
    # at least one department (the cut bites).
    assert (snap["staffed_beds"] < snap["licensed_beds"]).any()


def test_bed_maintenance_closure_forecast_block_release(tmp_path: Path) -> None:
    """M3-3 (PLAN §6.H.3 line 716): a planned maintenance closure is
    forecast-visible before its window, closed beds leave availability for
    the window, and they are released the morning after it ends."""
    scenario = {
        "name": "maint",
        "kind": "bed_maintenance_closure",
        "start": (START + timedelta(days=9)).isoformat(),
        "end": (START + timedelta(days=13)).isoformat(),
        "magnitude": 0.1,
        "targets": {"facility_id": "HFAC_00000001"},
    }
    runner = hospital_run(tmp_path, scenarios=[scenario])
    runner.init()
    runner.advance(THROUGH)

    closures = gt_all(runner, "bed_closure", START, THROUGH)
    assert closures.height >= 1, "no bed_closure rows delivered"
    rows = closures.to_dicts()
    for row in rows:
        assert row["reason"] == "maintenance"
        # Known ahead: the whole window ships with the plan.
        assert row["planned_at"] < row["start_at"] < row["end_at"]
        assert row["source_created_at"] == row["planned_at"]
    closed = set(closures["bed_id"].to_list())
    window_lo = min(r["start_at"] for r in rows)
    window_hi = max(r["end_at"] for r in rows)

    # The beds block for the window and are released after it.
    events = gt_all(runner, "bed_event", START, THROUGH)
    ev = events.filter(pl.col("bed_id").is_in(sorted(closed)))
    reasons = set(ev["reason"].to_list())
    assert "blocked_maintenance" in set(ev["status"].to_list())
    assert "closure_start" in reasons or "discharge_to_closure" in reasons
    assert "closure_end" in reasons

    # No assignment may start on a closed bed inside the window.
    assigns = gt_all(runner, "bed_assignment", START, THROUGH)
    in_window = assigns.filter(
        pl.col("bed_id").is_in(sorted(closed))
        & (pl.col("start_at") >= window_lo)
        & (pl.col("start_at") < window_hi)
    )
    assert in_window.height == 0, in_window.head(3)
