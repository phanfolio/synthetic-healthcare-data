from __future__ import annotations

from common.config.models import ScenarioConfig
from projects.behavioral_telehealth.pipeline import generate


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
