from __future__ import annotations

from common.simulation.rng import RNGManager
from projects.hospital_system.generators.org import OrgGenerator


def _gen(config, seed: int = 1) -> OrgGenerator:
    return OrgGenerator(RNGManager(seed).stream("org"), config)


def test_facilities(config):
    facilities = _gen(config).facilities()
    assert len(facilities) == 2
    assert len({f["facility_id"] for f in facilities}) == 2


def test_departments_reference_facilities(config):
    gen = _gen(config)
    facilities = gen.facilities()
    departments = gen.departments()
    facility_ids = {f["facility_id"] for f in facilities}
    # Riverside has 3, Lakeside has 2.
    assert len(departments) == 5
    for d in departments:
        assert d["facility_id"] in facility_ids
        assert d["department_type"] in config.departments


def test_beds_reference_departments_and_valid_types(config):
    gen = _gen(config)
    departments = gen.departments()
    beds = gen.beds(departments)
    department_ids = {d["department_id"] for d in departments}
    assert beds
    for b in beds:
        assert b["department_id"] in department_ids
        assert b["status"] == "available"
    dept_type_of = {d["department_id"]: d["department_type"] for d in departments}
    for b in beds:
        allowed = config.departments[dept_type_of[b["department_id"]]].bed_types
        assert b["bed_type"] in allowed


def test_deterministic(config):
    gen = _gen(config)
    a = gen.beds(gen.departments())
    gen2 = _gen(config)
    b = gen2.beds(gen2.departments())
    assert a == b
