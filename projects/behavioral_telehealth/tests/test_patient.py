from __future__ import annotations

from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.generators.insurance import InsuranceGenerator
from projects.behavioral_telehealth.generators.patient import PatientGenerator


def _gen(config, period, seed: int = 1) -> PatientGenerator:
    rng = RNGManager(seed)
    return PatientGenerator(
        config,
        period,
        rng.derive_seed("patient"),
        rng.stream("patient.profile"),
        rng.stream("patient.coverage"),
        rng.stream("patient.intake"),
    )


def test_patients_count_and_domains(config, period):
    patients = _gen(config, period).patients()
    assert len(patients) == 100
    assert len({p["patient_id"] for p in patients}) == 100
    assert all(p["state"] in config.states for p in patients)
    assert all(18 <= p["age"] <= 64 for p in patients)


def test_coverage_referential(config, period):
    gen = _gen(config, period)
    patient_ids = {p["patient_id"] for p in gen.patients()}
    plans = InsuranceGenerator(RNGManager(2).stream("insurance"), config).plans()
    plan_ids = {p["plan_id"] for p in plans}
    for c in gen.coverage(plans):
        assert c["patient_id"] in patient_ids
        assert c["plan_id"] in plan_ids


def test_intakes_referential_and_status(config, period):
    gen = _gen(config, period)
    patient_ids = {p["patient_id"] for p in gen.patients()}
    intakes = gen.intakes()
    assert len(intakes) == 100
    for intake in intakes:
        assert intake["patient_id"] in patient_ids
        assert intake["intake_status"] in {"completed", "abandoned"}
        assert intake["referral_source"] in config.referral_sources
        assert intake["presenting_concern"] in config.presenting_concerns
        assert intake["service_needed"] in config.services
        if intake["intake_status"] == "completed":
            assert intake["completion_date"] is not None
        else:
            assert intake["completion_date"] is None


def test_deterministic(config, period):
    assert _gen(config, period).patients() == _gen(config, period).patients()
