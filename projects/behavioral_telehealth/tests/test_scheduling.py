from __future__ import annotations

from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.generators.insurance import InsuranceGenerator
from projects.behavioral_telehealth.generators.patient import PatientGenerator
from projects.behavioral_telehealth.generators.provider import ProviderGenerator
from projects.behavioral_telehealth.generators.schedule import ScheduleGenerator
from projects.behavioral_telehealth.simulation.scheduling import SchedulingSimulation


def _run(config, period, seed: int = 1):
    rng = RNGManager(seed)
    insurance = InsuranceGenerator(rng.stream("insurance"), config)
    provider_gen = ProviderGenerator(rng.stream("provider"), config, period, seed=seed)
    patient_gen = PatientGenerator(rng.stream("patient"), config, period, seed=seed)
    schedule_gen = ScheduleGenerator(rng.stream("schedule"), config, period)

    plans = insurance.plans()
    licenses = provider_gen.licenses()
    network = provider_gen.network_participation(plans)
    patients = patient_gen.patients()
    coverage = patient_gen.coverage(plans)
    intakes = patient_gen.intakes()
    slots = schedule_gen.slots(schedule_gen.schedules(), schedule_gen.time_off())

    sim = SchedulingSimulation(rng.stream("scheduling"), config, period)
    return sim.run(intakes, patients, coverage, licenses, network, slots)


def test_no_slot_double_booking(config, period):
    result = _run(config, period)
    appt_slots = [a["slot_id"] for a in result["appointments"]]
    assert len(appt_slots) == len(set(appt_slots))


def test_booked_slots_marked(config, period):
    result = _run(config, period)
    booked_ids = {a["slot_id"] for a in result["appointments"]}
    slots = {s["slot_id"]: s for s in result["slots"]}
    for slot_id in booked_ids:
        assert slots[slot_id]["status"] == "booked"


def test_appointments_respect_hard_constraints(config, period):
    result = _run(config, period)
    requests = {r["request_id"]: r for r in result["scheduling_requests"]}

    # Rebuild eligibility inputs for verification.
    rng = RNGManager(1)
    insurance = InsuranceGenerator(rng.stream("insurance"), config)
    provider_gen = ProviderGenerator(rng.stream("provider"), config, period, seed=1)
    patient_gen = PatientGenerator(rng.stream("patient"), config, period, seed=1)
    plans = insurance.plans()
    licenses = provider_gen.licenses()
    network = provider_gen.network_participation(plans)
    patients = patient_gen.patients()
    coverage = patient_gen.coverage(plans)

    state_of = {p["patient_id"]: p["state"] for p in patients}
    plan_of = {c["patient_id"]: c["plan_id"] for c in coverage}
    licenses_of = {}
    for lic in licenses:
        licenses_of.setdefault(lic["provider_id"], []).append(lic)
    network_of = {}
    for n in network:
        network_of.setdefault(n["provider_id"], set()).add(n["plan_id"])

    for appt in result["appointments"]:
        req = requests[appt["request_id"]]
        state = state_of[appt["patient_id"]]
        plan = plan_of[appt["patient_id"]]

        licensed = any(
            lic["state"] == state
            and lic["effective_date"] <= req["requested_at"] <= lic["expiration_date"]
            for lic in licenses_of[appt["provider_id"]]
        )
        assert licensed, f"{appt['provider_id']} not licensed in {state}"
        assert plan in network_of.get(appt["provider_id"], set())


def test_status_history_valid_transitions(config, period):
    result = _run(config, period)
    by_appt = {}
    for row in result["appointment_status_history"]:
        by_appt.setdefault(row["appointment_id"], []).append(row)

    appt_final = {a["appointment_id"]: a["status"] for a in result["appointments"]}
    for appt_id, rows in by_appt.items():
        assert rows[0]["status"] == "scheduled"
        assert rows[-1]["status"] == appt_final[appt_id]
        assert rows[-1]["status"] in {"completed", "cancelled", "no_show"}
        assert len(rows) == 2


def test_request_dispositions(config, period):
    result = _run(config, period)
    valid = {"booked", "waitlisted", "no_eligible_provider", "uninsured"}
    for r in result["scheduling_requests"]:
        assert r["disposition"] in valid
    booked = [r for r in result["scheduling_requests"] if r["disposition"] == "booked"]
    assert len(booked) == len(result["appointments"])


def test_deterministic(config, period):
    a = _run(config, period)
    b = _run(config, period)
    assert a["appointments"] == b["appointments"]
    assert a["scheduling_requests"] == b["scheduling_requests"]
