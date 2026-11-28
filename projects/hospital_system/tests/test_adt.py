from __future__ import annotations

import polars as pl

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
    return sim.run(departments, beds, patients)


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


def test_every_assignment_has_admitted_and_discharged_events(config, period):
    result = _run(config, period)
    admitted = {
        (e["patient_id"], e["bed_id"])
        for e in result["adt_events"]
        if e["event_type"] == "admitted"
    }
    discharged = {
        (e["patient_id"], e["bed_id"])
        for e in result["adt_events"]
        if e["event_type"] == "discharged"
    }
    for ba in result["bed_assignments"]:
        key = (ba["patient_id"], ba["bed_id"])
        assert key in admitted and key in discharged


def test_deterministic(config, period):
    a = _run(config, period)
    b = _run(config, period)
    assert a["adt_events"] == b["adt_events"]
    assert a["bed_assignments"] == b["bed_assignments"]
