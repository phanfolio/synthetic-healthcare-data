from __future__ import annotations

from common.simulation.rng import RNGManager
from projects.hospital_system.generators.org import OrgGenerator
from projects.hospital_system.generators.patient import PatientGenerator
from projects.hospital_system.generators.workforce import WorkforceGenerator


def _wf(config, period, seed: int = 1) -> WorkforceGenerator:
    rng = RNGManager(seed)
    return WorkforceGenerator(
        config,
        period,
        rng.derive_seed("workforce"),
        rng.stream("workforce.profile"),
        rng.stream("workforce.shifts"),
    )


def test_patients_count_and_domains(config, period):
    gen = PatientGenerator(RNGManager(1).stream("patient"), config, period, seed=1)
    patients = gen.patients()
    assert len(patients) == config.num_patients
    assert len({p["patient_id"] for p in patients}) == config.num_patients
    assert all(18 <= p["age"] <= 64 for p in patients)


def test_employees_reference_departments(config, period):
    org = OrgGenerator(RNGManager(1).stream("org"), config)
    departments = org.departments()
    gen = _wf(config, period)
    employees = gen.employees(departments)
    department_ids = {d["department_id"] for d in departments}
    assert len(employees) == 50
    for e in employees:
        assert e["department_id"] in department_ids
        assert e["role"] in config.roles


def test_shifts_reference_employees_and_domains(config, period):
    org = OrgGenerator(RNGManager(1).stream("org"), config)
    departments = org.departments()
    gen = _wf(config, period)
    employees = gen.employees(departments)
    shifts = gen.shifts(employees)
    employee_ids = {e["employee_id"] for e in employees}
    assert shifts.height > 0
    assert shifts["employee_id"].is_in(employee_ids).all()
    assert shifts["shift_type"].is_in(config.shift_types).all()
    assert (shifts["shift_date"] <= period.end).all()


def test_deterministic(config, period):
    org = OrgGenerator(RNGManager(1).stream("org"), config)
    departments = org.departments()
    gen1 = _wf(config, period)
    gen2 = _wf(config, period)
    assert gen1.employees(departments) == gen2.employees(departments)
    assert gen1.shifts(gen1.employees(departments)).equals(gen2.shifts(gen2.employees(departments)))
