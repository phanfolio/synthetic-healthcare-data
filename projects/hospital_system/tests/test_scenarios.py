from __future__ import annotations

from common.config.models import ScenarioConfig
from common.simulation.rng import RNGManager
from projects.hospital_system.generators.org import OrgGenerator
from projects.hospital_system.generators.patient import PatientGenerator
from projects.hospital_system.simulation.adt import AdtSimulation


def test_staffing_reduction_closes_beds(config, period):
    rng = RNGManager(1)
    org = OrgGenerator(rng.stream("org"), config)
    departments = org.departments()
    beds = org.beds(departments)
    patients = PatientGenerator(rng.stream("patient"), config, period, seed=1).patients()

    scenarios = [ScenarioConfig(name="staffing_shortage", kind="staffing_reduction", magnitude=0.5)]
    result = AdtSimulation(rng.stream("adt"), config, period).run(
        departments, beds, patients, scenarios
    )

    assert result["bed_closures"]
    closed_beds = {c["bed_id"] for c in result["bed_closures"]}
    assigned_beds = {ba["bed_id"] for ba in result["bed_assignments"]}
    assert closed_beds.isdisjoint(assigned_beds)


def test_no_scenario_no_closures(config, period):
    rng = RNGManager(1)
    org = OrgGenerator(rng.stream("org"), config)
    departments = org.departments()
    beds = org.beds(departments)
    patients = PatientGenerator(rng.stream("patient"), config, period, seed=1).patients()
    result = AdtSimulation(rng.stream("adt"), config, period).run(departments, beds, patients, [])
    assert result["bed_closures"] == []
