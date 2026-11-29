from __future__ import annotations

from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.generators.clinical import ClinicalGenerator

from .test_scheduling import _run


def test_encounters_correspond_to_completed_appointments(config, period):
    result = _run(config, period)
    gen = ClinicalGenerator(RNGManager(9).stream("clinical"), config)
    encounters = gen.encounters(
        result["appointments"], result["scheduling_requests"], _intakes(config, period)
    )
    completed = [a for a in result["appointments"] if a["status"] == "completed"]
    assert len(encounters) == len(completed)

    appt_ids = {a["appointment_id"] for a in result["appointments"]}
    patient_ids = {a["patient_id"] for a in result["appointments"]}
    provider_ids = {a["provider_id"] for a in result["appointments"]}
    for e in encounters:
        assert e["appointment_id"] in appt_ids
        assert e["patient_id"] in patient_ids
        assert e["provider_id"] in provider_ids


def test_assessments_reference_encounters_and_scores_in_range(config, period):
    result = _run(config, period)
    gen = ClinicalGenerator(RNGManager(9).stream("clinical"), config)
    encounters = gen.encounters(
        result["appointments"], result["scheduling_requests"], _intakes(config, period)
    )
    assessments = gen.assessments(encounters)
    encounter_ids = {e["encounter_id"] for e in encounters}
    for a in assessments:
        assert a["encounter_id"] in encounter_ids
        if a["assessment_type"] == "PHQ-9":
            assert 0 <= a["score"] <= 27
        else:
            assert 0 <= a["score"] <= 21


def test_deterministic(config, period):
    result = _run(config, period)
    intakes = _intakes(config, period)
    gen = ClinicalGenerator(RNGManager(9).stream("clinical"), config)
    encounters = gen.encounters(result["appointments"], result["scheduling_requests"], intakes)
    a = gen.assessments(encounters)
    gen2 = ClinicalGenerator(RNGManager(9).stream("clinical"), config)
    b = gen2.assessments(
        gen2.encounters(result["appointments"], result["scheduling_requests"], intakes)
    )
    assert a == b


def _intakes(config, period):
    # Reproduce the same intakes the scheduling simulation consumed.
    from projects.behavioral_telehealth.generators.patient import PatientGenerator

    rng = RNGManager(1)
    return PatientGenerator(
        config,
        period,
        rng.derive_seed("patient"),
        rng.stream("patient.profile"),
        rng.stream("patient.coverage"),
        rng.stream("patient.intake"),
    ).intakes()
