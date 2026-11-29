from __future__ import annotations

from common.config.models import ScenarioConfig
from common.simulation.rng import RNGManager
from projects.hospital_system.generators.org import OrgGenerator
from projects.hospital_system.generators.patient import PatientGenerator
from projects.hospital_system.simulation.adt import AdtSimulation


def _run(config, period, scenarios, seed: int = 1):
    rng = RNGManager(seed)
    org = OrgGenerator(rng.stream("org"), config)
    departments = org.departments()
    beds = org.beds(departments)
    patients = PatientGenerator(rng.stream("patient"), config, period, seed=seed).patients()
    return AdtSimulation(rng.stream("adt"), config, period).run(
        departments, beds, patients, scenarios, scenario_rng=rng.stream("scenario")
    )


def test_staffing_reduction_closes_beds(config, period):
    scenarios = [ScenarioConfig(name="staffing_shortage", kind="staffing_reduction", magnitude=0.5)]
    result = _run(config, period, scenarios)

    assert result["bed_closures"]
    closed_beds = {c["bed_id"] for c in result["bed_closures"]}
    assigned_beds = {ba["bed_id"] for ba in result["bed_assignments"]}
    assert closed_beds.isdisjoint(assigned_beds)


def test_no_scenario_no_closures(config, period):
    result = _run(config, period, [])
    assert result["bed_closures"] == []


def test_overlapping_scenarios_emit_no_duplicate_closure_rows(config, period):
    scenarios = [
        ScenarioConfig(name="shortage_a", kind="staffing_reduction", magnitude=0.5),
        ScenarioConfig(name="shortage_b", kind="staffing_reduction", magnitude=0.5),
    ]
    result = _run(config, period, scenarios)

    keys = [(c["bed_id"], c["department_id"]) for c in result["bed_closures"]]
    assert len(keys) == len(set(keys))


def test_full_closure_diverts_without_hanging(config, period):
    scenarios = [ScenarioConfig(name="full_closure", kind="staffing_reduction", magnitude=1.0)]
    result = _run(config, period, scenarios)

    lwbs = [e for e in result["adt_events"] if e["event_type"] == "left_without_being_seen"]
    assert lwbs
    assert not result["bed_assignments"]
