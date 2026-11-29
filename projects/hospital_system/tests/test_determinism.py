from __future__ import annotations

from projects.hospital_system.pipeline import generate

# Entities generated upstream of the simulation, ordered by entity index.
UPSTREAM = ("facility", "department", "employee", "patient")


def test_increasing_population_does_not_reshuffle(config, period):
    small = config.model_copy(update={"num_employees": 20, "num_patients": 80})
    large = config.model_copy(update={"num_employees": 35, "num_patients": 140})
    a = generate(small, period, seed=42)
    b = generate(large, period, seed=42)
    for entity in UPSTREAM:
        assert a[entity] == b[entity][: len(a[entity])], (
            f"{entity} reshuffled when the population grew"
        )
