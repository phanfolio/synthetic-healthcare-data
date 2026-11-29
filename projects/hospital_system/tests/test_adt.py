from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

import polars as pl

from common.config.models import SimulationPeriod
from common.simulation.rng import RNGManager
from common.validation.checks import check_non_overlapping_intervals
from projects.hospital_system.generators.org import OrgGenerator
from projects.hospital_system.generators.patient import PatientGenerator
from projects.hospital_system.simulation.adt import AdtSimulation


def _run(config, period, seed: int = 1):
    rng = RNGManager(seed)
    org = OrgGenerator(rng.stream("org"), config)
    departments = org.departments()
    beds = org.beds(departments)
    patients = PatientGenerator(rng.stream("patient"), config, period, seed=seed).patients()
    sim = AdtSimulation(rng.stream("adt"), config, period)
    return sim.run(departments, beds, patients, scenario_rng=rng.stream("scenario"))


def test_adt_events_and_assignments_present(config, period):
    result = _run(config, period)
    assert result["adt_events"]
    assert result["bed_assignments"]


def test_no_bed_double_occupancy(config, period):
    result = _run(config, period)
    df = pl.DataFrame(result["bed_assignments"])
    findings = check_non_overlapping_intervals(
        df, "bed_id", "admitted_at", "discharged_at", "bed_assignment"
    )
    assert findings == []


def test_events_reference_valid_departments_and_beds(config, period):
    rng = RNGManager(1)
    org = OrgGenerator(rng.stream("org"), config)
    departments = org.departments()
    beds = org.beds(departments)
    result = _run(config, period)
    department_ids = {d["department_id"] for d in departments}
    bed_ids = {b["bed_id"] for b in beds}
    for event in result["adt_events"]:
        assert event["department_id"] in department_ids
        if event["bed_id"] is not None:
            assert event["bed_id"] in bed_ids
        assert event["recorded_at"] >= event["occurred_at"]


def test_every_assignment_has_admitted_and_terminal_event(config, period):
    result = _run(config, period)
    admitted = {
        (e["patient_id"], e["bed_id"])
        for e in result["adt_events"]
        if e["event_type"] == "admitted"
    }
    terminal = {
        (e["patient_id"], e["bed_id"])
        for e in result["adt_events"]
        if e["event_type"] in ("discharged", "transferred")
    }
    for ba in result["bed_assignments"]:
        key = (ba["patient_id"], ba["bed_id"])
        assert key in admitted and key in terminal


def test_deterministic(config, period):
    a = _run(config, period)
    b = _run(config, period)
    assert a["adt_events"] == b["adt_events"]
    assert a["bed_assignments"] == b["bed_assignments"]


def test_arrival_before_admission(config, period):
    result = _run(config, period)
    arrivals = {
        e["patient_id"]: e["occurred_at"]
        for e in result["adt_events"]
        if e["event_type"] == "arrival"
    }
    for ba in result["bed_assignments"]:
        assert arrivals[ba["patient_id"]] <= ba["admitted_at"]


def test_emergency_transfer_flow(config, period):
    result = _run(config, period)
    events = result["adt_events"]
    transferred = {e["patient_id"] for e in events if e["event_type"] == "transferred"}
    assert transferred, "expected at least one emergency-to-inpatient transfer"

    by_patient = defaultdict(list)
    for ba in result["bed_assignments"]:
        by_patient[ba["patient_id"]].append(ba)

    transferred_beds = {
        (e["patient_id"], e["bed_id"]) for e in events if e["event_type"] == "transferred"
    }
    for pid in transferred:
        bas = sorted(by_patient[pid], key=lambda b: b["admitted_at"])
        assert len(bas) == 2
        ed_ba, in_ba = bas
        assert ed_ba["bed_id"] != in_ba["bed_id"]
        assert in_ba["admitted_at"] >= ed_ba["discharged_at"]
        assert (pid, ed_ba["bed_id"]) in transferred_beds


def test_dst_period_no_crash_and_ordered(config):
    dst_period = SimulationPeriod(start=date(2024, 3, 1), end=date(2024, 11, 30))
    dst_config = config.model_copy(update={"num_patients": 2500})
    result = _run(dst_config, dst_period)

    arrivals = {
        e["patient_id"]: e["occurred_at"]
        for e in result["adt_events"]
        if e["event_type"] == "arrival"
    }
    assert arrivals
    for ba in result["bed_assignments"]:
        assert arrivals[ba["patient_id"]] <= ba["admitted_at"]

    tz = ZoneInfo("America/New_York")
    first = min(arrivals.values())
    last = max(arrivals.values())
    assert first < datetime(2024, 3, 10, tzinfo=tz)
    assert last > datetime(2024, 11, 3, tzinfo=tz)
