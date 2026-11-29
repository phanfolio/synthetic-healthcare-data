from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime

from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.generators.insurance import InsuranceGenerator
from projects.behavioral_telehealth.generators.patient import PatientGenerator
from projects.behavioral_telehealth.generators.provider import ProviderGenerator
from projects.behavioral_telehealth.generators.schedule import ScheduleGenerator
from projects.behavioral_telehealth.simulation.scheduling import SchedulingSimulation, active_at


def _gens(rng, config, period, seed=1):
    provider_gen = ProviderGenerator(
        config,
        period,
        rng.derive_seed("provider"),
        rng.stream("provider.profile"),
        rng.stream("provider.license"),
        rng.stream("provider.network"),
    )
    patient_gen = PatientGenerator(
        config,
        period,
        rng.derive_seed("patient"),
        rng.stream("patient.profile"),
        rng.stream("patient.coverage"),
        rng.stream("patient.intake"),
    )
    schedule_gen = ScheduleGenerator(
        config, period, rng.stream("schedule.template"), rng.stream("schedule.time_off")
    )
    return provider_gen, patient_gen, schedule_gen


def _run(config, period, seed: int = 1):
    rng = RNGManager(seed)
    insurance = InsuranceGenerator(rng.stream("insurance"), config)
    provider_gen, patient_gen, schedule_gen = _gens(rng, config, period, seed)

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
    slots = {s["slot_id"]: s for s in result["slots"]}
    for a in result["appointments"]:
        s = slots[a["slot_id"]]
        if a["status"] == "cancelled":
            assert s["status"] == "available"
            assert s["released_at"] is not None
        else:
            assert s["status"] == "booked"


def test_appointments_respect_hard_constraints(config, period):
    result = _run(config, period)

    # Rebuild eligibility inputs for verification.
    rng = RNGManager(1)
    insurance = InsuranceGenerator(rng.stream("insurance"), config)
    provider_gen, patient_gen, _ = _gens(rng, config, period, 1)
    plans = insurance.plans()
    licenses = provider_gen.licenses()
    network = provider_gen.network_participation(plans)
    patients = patient_gen.patients()
    coverage = patient_gen.coverage(plans)

    state_of = {p["patient_id"]: p["state"] for p in patients}
    licenses_of = defaultdict(list)
    for lic in licenses:
        licenses_of[lic["provider_id"]].append(lic)
    network_of = defaultdict(list)
    for n in network:
        network_of[n["provider_id"]].append(n)
    coverage_of = defaultdict(list)
    for c in coverage:
        coverage_of[c["patient_id"]].append(c)

    for appt in result["appointments"]:
        state = state_of[appt["patient_id"]]
        on_date = appt["scheduled_start"].date()

        assert any(
            lic["state"] == state and active_at(lic, on_date, end_key="expiration_date")
            for lic in licenses_of[appt["provider_id"]]
        ), f"{appt['provider_id']} not licensed in {state} on {on_date}"

        plan = next(
            (c["plan_id"] for c in coverage_of[appt["patient_id"]] if active_at(c, on_date)),
            None,
        )
        assert plan is not None, f"{appt['patient_id']} has no active coverage on {on_date}"
        assert any(
            n["plan_id"] == plan and active_at(n, on_date)
            for n in network_of.get(appt["provider_id"], [])
        )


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
        times = [r["at"] for r in rows]
        assert times == sorted(times), f"status history out of order for {appt_id}"


def test_request_dispositions(config, period):
    result = _run(config, period)
    valid = {"booked", "waitlisted", "no_eligible_provider", "uninsured"}
    for r in result["scheduling_requests"]:
        assert r["disposition"] in valid
    booked = [r for r in result["scheduling_requests"] if r["disposition"] == "booked"]
    assert len(booked) == len(result["appointments"])


def test_rejection_reasons_recorded(config, period):
    result = _run(config, period)
    for r in result["scheduling_requests"]:
        assert isinstance(r["rejection_reasons"], str)
        if r["disposition"] == "booked":
            assert r["rejection_reasons"] == ""
        elif r["disposition"] == "uninsured":
            assert (
                "no_coverage" in r["rejection_reasons"]
                or "no_active_coverage" in r["rejection_reasons"]
            )


def test_cancelled_appointment_releases_slot(config, period):
    result = _run(config, period)
    slots = {s["slot_id"]: s for s in result["slots"]}
    released = {
        h["slot_id"] for h in result.get("slot_status_history", []) if h["status"] == "released"
    }
    cancelled = [a for a in result["appointments"] if a["status"] == "cancelled"]
    assert cancelled
    for a in cancelled:
        assert slots[a["slot_id"]]["status"] == "available"
        assert slots[a["slot_id"]]["released_at"] is not None
        assert a["slot_id"] in released


def test_weekly_capacity_enforced(config, period):
    cfg = config.model_copy(update={"min_weekly_appointments": 1, "max_weekly_appointments": 1})
    result = _run(cfg, period)
    booked_by_week = defaultdict(int)
    for a in result["appointments"]:
        year, week, _ = a["scheduled_start"].isocalendar()
        booked_by_week[(a["provider_id"], year, week)] += 1
    assert all(v <= 1 for v in booked_by_week.values())


def _slot_run(config, period, intakes, patients, coverage, licenses, network, slots):
    sim = SchedulingSimulation(RNGManager(7).stream("scheduling"), config, period)
    return sim.run(intakes, patients, coverage, licenses, network, slots)


def test_license_expiring_between_request_and_slot_excludes_provider(config, period):
    tz = period.tz
    intakes = [
        {
            "intake_id": "INT_0",
            "patient_id": "PAT_0",
            "intake_status": "completed",
            "completion_date": date(2024, 1, 1),
            "service_needed": "Therapy",
        }
    ]
    patients = [{"patient_id": "PAT_0", "state": "NY"}]
    coverage = [
        {
            "patient_id": "PAT_0",
            "plan_id": "PLAN_000",
            "effective_date": date(2024, 1, 1),
            "termination_date": None,
        }
    ]
    licenses = [
        {
            "provider_id": "PROV_0000",
            "state": "NY",
            "license_number": "L1",
            "effective_date": date(2024, 1, 1),
            "expiration_date": date(2024, 1, 3),
        }
    ]
    network = [
        {
            "provider_id": "PROV_0000",
            "plan_id": "PLAN_000",
            "effective_date": date(2024, 1, 1),
            "termination_date": None,
        }
    ]
    slots = [
        {
            "slot_id": "SLOT_0",
            "provider_id": "PROV_0000",
            "slot_start": datetime(2024, 1, 10, 9, 0, tzinfo=tz),
            "slot_end": datetime(2024, 1, 10, 9, 30, tzinfo=tz),
            "status": "available",
        }
    ]
    result = _slot_run(config, period, intakes, patients, coverage, licenses, network, slots)
    assert result["appointments"] == []
    assert result["scheduling_requests"][0]["disposition"] == "no_eligible_provider"


def test_coverage_termination_before_slot_excludes_patient(config, period):
    tz = period.tz
    intakes = [
        {
            "intake_id": "INT_0",
            "patient_id": "PAT_0",
            "intake_status": "completed",
            "completion_date": date(2024, 1, 1),
            "service_needed": "Therapy",
        }
    ]
    patients = [{"patient_id": "PAT_0", "state": "NY"}]
    coverage = [
        {
            "patient_id": "PAT_0",
            "plan_id": "PLAN_000",
            "effective_date": date(2024, 1, 1),
            "termination_date": date(2024, 1, 2),
        }
    ]
    licenses = [
        {
            "provider_id": "PROV_0000",
            "state": "NY",
            "license_number": "L1",
            "effective_date": date(2024, 1, 1),
            "expiration_date": date(2025, 1, 1),
        }
    ]
    network = [
        {
            "provider_id": "PROV_0000",
            "plan_id": "PLAN_000",
            "effective_date": date(2024, 1, 1),
            "termination_date": None,
        }
    ]
    slots = [
        {
            "slot_id": "SLOT_0",
            "provider_id": "PROV_0000",
            "slot_start": datetime(2024, 1, 10, 9, 0, tzinfo=tz),
            "slot_end": datetime(2024, 1, 10, 9, 30, tzinfo=tz),
            "status": "available",
        }
    ]
    result = _slot_run(config, period, intakes, patients, coverage, licenses, network, slots)
    assert result["appointments"] == []
    assert result["scheduling_requests"][0]["disposition"] == "uninsured"


def test_network_termination_before_slot_excludes_provider(config, period):
    tz = period.tz
    intakes = [
        {
            "intake_id": "INT_0",
            "patient_id": "PAT_0",
            "intake_status": "completed",
            "completion_date": date(2024, 1, 1),
            "service_needed": "Therapy",
        }
    ]
    patients = [{"patient_id": "PAT_0", "state": "NY"}]
    coverage = [
        {
            "patient_id": "PAT_0",
            "plan_id": "PLAN_000",
            "effective_date": date(2024, 1, 1),
            "termination_date": None,
        }
    ]
    licenses = [
        {
            "provider_id": "PROV_0000",
            "state": "NY",
            "license_number": "L1",
            "effective_date": date(2024, 1, 1),
            "expiration_date": date(2025, 1, 1),
        }
    ]
    network = [
        {
            "provider_id": "PROV_0000",
            "plan_id": "PLAN_000",
            "effective_date": date(2024, 1, 1),
            "termination_date": date(2024, 1, 2),
        }
    ]
    slots = [
        {
            "slot_id": "SLOT_0",
            "provider_id": "PROV_0000",
            "slot_start": datetime(2024, 1, 10, 9, 0, tzinfo=tz),
            "slot_end": datetime(2024, 1, 10, 9, 30, tzinfo=tz),
            "status": "available",
        }
    ]
    result = _slot_run(config, period, intakes, patients, coverage, licenses, network, slots)
    assert result["appointments"] == []
    assert result["scheduling_requests"][0]["disposition"] == "no_eligible_provider"


def test_deterministic(config, period):
    a = _run(config, period)
    b = _run(config, period)
    assert a["appointments"] == b["appointments"]
    assert a["scheduling_requests"] == b["scheduling_requests"]
