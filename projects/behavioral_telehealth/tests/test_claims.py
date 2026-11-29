from __future__ import annotations

from datetime import date, datetime, time

from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.pipeline import generate
from projects.behavioral_telehealth.simulation.claims import ClaimsSimulation


def test_claims_reference_encounters(config, period):
    datasets = generate(config, period, seed=1)
    claims = datasets["claim"]
    encounters = datasets["encounter"]
    encounter_ids = {e["encounter_id"] for e in encounters}
    assert len(claims) == len(encounters)
    for c in claims:
        assert c["encounter_id"] in encounter_ids
        assert c["status"] in {"paid", "denied", "submitted", "pending"}


def test_claim_lines_and_events_reference_claims(config, period):
    datasets = generate(config, period, seed=1)
    claim_ids = {c["claim_id"] for c in datasets["claim"]}
    for line in datasets["claim_line"]:
        assert line["claim_id"] in claim_ids
    for event in datasets["claim_event"]:
        assert event["claim_id"] in claim_ids
        assert event["event_type"] in {"submitted", "denied", "resubmitted", "adjusted", "paid"}
    for payment in datasets["payment"]:
        assert payment["claim_id"] in claim_ids


def test_payments_match_paid_claims(config, period):
    datasets = generate(config, period, seed=1)
    paid_ids = {c["claim_id"] for c in datasets["claim"] if c["status"] == "paid"}
    assert paid_ids == {p["claim_id"] for p in datasets["payment"]}


def test_paid_claims_pay_less_than_billed(config, period):
    datasets = generate(config, period, seed=1)
    paid_ids = {c["claim_id"] for c in datasets["claim"] if c["status"] == "paid"}
    payments = {p["claim_id"]: p["amount"] for p in datasets["payment"]}
    charges = {c["claim_id"]: c["total_charge"] for c in datasets["claim"]}
    assert paid_ids
    for claim_id in paid_ids:
        assert payments[claim_id] < charges[claim_id]


def test_claim_lifecycle_ordering(config, period):
    datasets = generate(config, period, seed=1)
    events = {}
    for e in datasets["claim_event"]:
        events.setdefault(e["claim_id"], []).append(e)
    for rows in events.values():
        assert rows[0]["event_type"] == "submitted"
        times = [r["at"] for r in rows]
        assert times == sorted(times)
        assert rows[-1]["event_type"] in {"submitted", "denied", "resubmitted", "adjusted", "paid"}


def test_claim_events_within_period(config, period):
    datasets = generate(config, period, seed=1)
    horizon = datetime.combine(period.end, time.max, tzinfo=period.tz)
    for e in datasets["claim_event"]:
        assert e["at"] <= horizon


def test_denial_varies_by_plan(config, period):
    cfg = config.model_copy(
        update={
            "claim_denial_rates": {
                "Aetna:PPO": {"Psychiatric Evaluation": 1.0, "Therapy": 1.0},
                "BCBS:PPO": {"Psychiatric Evaluation": 0.0, "Therapy": 0.0},
            },
            "resubmission_rate": 0.0,
        }
    )
    tz = period.tz
    encounters = []
    coverage = []
    # PLAN_000 -> Aetna:PPO, PLAN_002 -> BCBS:PPO.
    for i in range(20):
        encounters.append(
            {
                "encounter_id": f"ENC_{i}",
                "patient_id": f"P_AETNA_{i}",
                "provider_id": f"PROV_{i}",
                "encounter_date": datetime(2024, 1, 15, 9, 0, tzinfo=tz),
                "service": "Psychiatric Evaluation",
            }
        )
        coverage.append(
            {
                "patient_id": f"P_AETNA_{i}",
                "plan_id": "PLAN_000",
                "effective_date": date(2024, 1, 1),
                "termination_date": None,
            }
        )
        encounters.append(
            {
                "encounter_id": f"ENC_{20 + i}",
                "patient_id": f"P_BCBS_{i}",
                "provider_id": f"PROV_{20 + i}",
                "encounter_date": datetime(2024, 1, 15, 9, 0, tzinfo=tz),
                "service": "Psychiatric Evaluation",
            }
        )
        coverage.append(
            {
                "patient_id": f"P_BCBS_{i}",
                "plan_id": "PLAN_002",
                "effective_date": date(2024, 1, 1),
                "termination_date": None,
            }
        )

    sim = ClaimsSimulation(RNGManager(11).stream("claims"), cfg, period)
    result = sim.run(encounters, coverage)

    aetna = [c for c in result["claims"] if c["plan_id"] == "PLAN_000"]
    bcbs = [c for c in result["claims"] if c["plan_id"] == "PLAN_002"]
    assert aetna and bcbs
    assert all(c["status"] == "denied" for c in aetna)
    assert all(c["status"] == "paid" for c in bcbs)
