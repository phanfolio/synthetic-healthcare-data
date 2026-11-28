from __future__ import annotations

from datetime import date

import pytest

from common.config.models import SimulationPeriod
from common.simulation.rng import RNGManager
from projects.hospital_system.generators.org import OrgGenerator
from projects.hospital_system.generators.patient import PatientGenerator
from projects.hospital_system.generators.workforce import WorkforceGenerator


@pytest.fixture
def period() -> SimulationPeriod:
    return SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 6, 30))


def test_patients_count_and_domains(config, period):
    gen = PatientGenerator(RNGManager(1).stream("patient"), config, period, seed=1)
    patients = gen.patients()
    assert len(patients) == 100
    assert len({p["patient_id"] for p in patients}) == 100
    assert all(18 <= p["age"] <= 64 for p in patients)


def test_employees_reference_departments(config, period):
    org = OrgGenerator(RNGManager(1).stream("org"), config)
    departments = org.departments()
    gen = WorkforceGenerator(RNGManager(1).stream("workforce"), config, period, seed=1)
    employees = gen.employees(departments)
    department_ids = {d["department_id"] for d in departments}
    assert len(employees) == 50
    for e in employees:
        assert e["department_id"] in department_ids
        assert e["role"] in config.roles


def test_shifts_reference_employees_and_domains(config, period):
    org = OrgGenerator(RNGManager(1).stream("org"), config)
    departments = org.departments()
    gen = WorkforceGenerator(RNGManager(1).stream("workforce"), config, period, seed=1)
    employees = gen.employees(departments)
    shifts = gen.shifts(employees)
    employee_ids = {e["employee_id"] for e in employees}
    assert shifts
    for s in shifts:
        assert s["employee_id"] in employee_ids
        assert s["shift_type"] in config.shift_types
        assert s["shift_date"] <= period.end


def test_deterministic(config, period):
    org = OrgGenerator(RNGManager(1).stream("org"), config)
    departments = org.departments()
    gen1 = WorkforceGenerator(RNGManager(1).stream("workforce"), config, period, seed=1)
    gen2 = WorkforceGenerator(RNGManager(1).stream("workforce"), config, period, seed=1)
    assert gen1.employees(departments) == gen2.employees(departments)
    assert gen1.shifts(gen1.employees(departments)) == gen2.shifts(gen2.employees(departments))
