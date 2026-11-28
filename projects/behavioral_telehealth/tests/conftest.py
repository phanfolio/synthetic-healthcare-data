from __future__ import annotations

from datetime import date

import pytest

from common.config.models import SimulationPeriod
from common.generators.person import AgeGroup, PersonConfig
from projects.behavioral_telehealth.config.models import BehavioralTelehealthConfig, PayerSpec


@pytest.fixture
def period() -> SimulationPeriod:
    return SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 12, 31))


@pytest.fixture
def config() -> BehavioralTelehealthConfig:
    return BehavioralTelehealthConfig(
        states=["NY", "CA", "TX"],
        specialties=["Psychiatry", "Addiction Medicine"],
        payers=[
            PayerSpec(name="Aetna", plans=["PPO", "HMO"]),
            PayerSpec(name="BCBS", plans=["PPO"]),
        ],
        referral_sources=["Self", "Provider Referral"],
        presenting_concerns=["Depression", "Anxiety"],
        services=["Psychiatric Evaluation", "Therapy"],
        demographics=PersonConfig(
            sex={"M": 0.5, "F": 0.5},
            race={"White": 0.6, "Black": 0.2, "Hispanic": 0.2},
            age_groups=[AgeGroup(label="adult", min=18, max=64, weight=1.0)],
        ),
        num_providers=10,
        num_patients=100,
        service_codes={"Psychiatric Evaluation": "90792", "Therapy": "90837"},
        service_fees={"Psychiatric Evaluation": 250.0, "Therapy": 175.0},
        denial_reasons=["Missing information", "Service not covered"],
    )
