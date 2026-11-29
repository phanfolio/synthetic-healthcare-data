from __future__ import annotations

from datetime import date

import pytest

from common.config.models import SimulationPeriod
from common.generators.person import AgeGroup, PersonConfig
from projects.hospital_system.config.models import (
    DepartmentSpec,
    FacilitySpec,
    HospitalSystemConfig,
)


@pytest.fixture
def period() -> SimulationPeriod:
    return SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 6, 30))


@pytest.fixture
def config() -> HospitalSystemConfig:
    return HospitalSystemConfig(
        facilities=[
            FacilitySpec(
                name="Riverside General",
                departments=["Emergency", "ICU", "General Medicine"],
            ),
            FacilitySpec(name="Lakeside Community", departments=["Emergency", "General Medicine"]),
        ],
        departments={
            "Emergency": DepartmentSpec(mean_beds=10, bed_types=["ED"]),
            "ICU": DepartmentSpec(mean_beds=8, bed_types=["ICU"]),
            "General Medicine": DepartmentSpec(mean_beds=20, bed_types=["General", "Telemetry"]),
        },
        demographics=PersonConfig(
            sex={"M": 0.5, "F": 0.5},
            race={"White": 0.6, "Black": 0.2, "Hispanic": 0.2},
            age_groups=[AgeGroup(label="adult", min=18, max=64, weight=1.0)],
        ),
        roles=["Registered Nurse", "Physician"],
        shift_types=["Day", "Night"],
        num_patients=1500,
        num_employees=50,
        los_days={"Emergency": 0.5, "ICU": 3.0, "General Medicine": 2.0},
        ed_arrival_rate_per_day=5.0,
        elective_arrival_rate_per_day=3.0,
        turnover_hours=1.0,
        discharge_delay_mean_hours=4.0,
        wage_rates={"Registered Nurse": 45.0, "Physician": 120.0},
        diagnoses=["Sepsis", "Pneumonia", "Heart Failure"],
    )
