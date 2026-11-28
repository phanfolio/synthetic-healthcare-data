from __future__ import annotations

from projects.behavioral_telehealth.pipeline import generate


def test_claims_reference_encounters(config, period):
    datasets = generate(config, period, seed=1)
    claims = datasets["claim"]
    encounters = datasets["encounter"]
    encounter_ids = {e["encounter_id"] for e in encounters}
    assert len(claims) == len(encounters)
    for c in claims:
        assert c["encounter_id"] in encounter_ids
        assert c["status"] in {"paid", "denied"}


def test_claim_lines_and_events_reference_claims(config, period):
    datasets = generate(config, period, seed=1)
    claim_ids = {c["claim_id"] for c in datasets["claim"]}
    for line in datasets["claim_line"]:
        assert line["claim_id"] in claim_ids
    for event in datasets["claim_event"]:
        assert event["claim_id"] in claim_ids
        assert event["event_type"] in {"submitted", "denied", "resubmitted", "paid"}
    for payment in datasets["payment"]:
        assert payment["claim_id"] in claim_ids


def test_payments_match_paid_claims(config, period):
    datasets = generate(config, period, seed=1)
    paid_ids = {c["claim_id"] for c in datasets["claim"] if c["status"] == "paid"}
    assert paid_ids == {p["claim_id"] for p in datasets["payment"]}


def test_claim_lifecycle_ordering(config, period):
    datasets = generate(config, period, seed=1)
    events = {}
    for e in datasets["claim_event"]:
        events.setdefault(e["claim_id"], []).append(e)
    for rows in events.values():
        assert rows[0]["event_type"] == "submitted"
        times = [r["at"] for r in rows]
        assert times == sorted(times)
        assert rows[-1]["event_type"] in {"paid", "denied"}
