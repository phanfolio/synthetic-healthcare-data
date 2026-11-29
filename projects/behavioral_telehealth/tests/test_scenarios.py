from __future__ import annotations

from common.config.models import ScenarioConfig
from projects.behavioral_telehealth.pipeline import generate, to_frames, validate


def test_provider_shortage_removes_all_appointments(config, period):
    cfg = config.model_copy(
        update={
            "scenarios": [ScenarioConfig(name="shortage", kind="provider_shortage", magnitude=1.0)]
        }
    )
    datasets = generate(cfg, period, seed=1)
    assert datasets["appointment"] == []
    assert all(r["disposition"] != "booked" for r in datasets["scheduling_request"])


def test_no_scenario_produces_appointments(config, period):
    datasets = generate(config, period, seed=1)
    assert datasets["appointment"]


def test_provider_shortage_does_not_orphan_rows(config, period):
    cfg = config.model_copy(
        update={
            "scenarios": [ScenarioConfig(name="shortage", kind="provider_shortage", magnitude=0.5)]
        }
    )
    datasets = generate(cfg, period, seed=1)
    provider_ids = {p["provider_id"] for p in datasets["provider"]}
    for entity in (
        "provider_schedule",
        "time_off",
        "appointment_slot",
        "state_license",
        "network_participation",
    ):
        assert all(r["provider_id"] in provider_ids for r in datasets[entity]), (
            f"{entity} has orphaned rows"
        )
    assert validate(to_frames(datasets)).ok
