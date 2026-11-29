from __future__ import annotations

from projects.behavioral_telehealth.pipeline import generate

# Entities generated upstream of the simulations; their records are ordered by
# entity index, so growing the population must leave existing records intact.
UPSTREAM = (
    "payer",
    "plan",
    "provider",
    "state_license",
    "network_participation",
    "patient",
    "patient_coverage",
    "intake",
    "provider_schedule",
    "time_off",
)


def _slot_granules(slots):
    return [(s["slot_id"], s["provider_id"], s["slot_start"], s["slot_end"]) for s in slots]


def test_increasing_population_does_not_reshuffle(config, period):
    small = config.model_copy(update={"num_patients": 80, "num_providers": 8})
    large = config.model_copy(update={"num_patients": 130, "num_providers": 14})
    a = generate(small, period, seed=42)
    b = generate(large, period, seed=42)
    for entity in UPSTREAM:
        assert a[entity] == b[entity][: len(a[entity])], (
            f"{entity} reshuffled when the population grew"
        )
    # Slot *identity* must be prefix-stable even though the simulation mutates
    # slot *status* differently for the two populations.
    assert (
        _slot_granules(a["appointment_slot"])
        == _slot_granules(b["appointment_slot"])[: len(a["appointment_slot"])]
    ), "appointment_slot granules reshuffled"
