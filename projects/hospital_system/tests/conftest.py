from __future__ import annotations

import pytest

from common.generators.person import AgeGroup, PersonConfig
from projects.hospital_system.config.models import (
    DepartmentSpec,
    FacilitySpec,
    HospitalSystemConfig,
)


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
        num_patients=100,
        num_employees=50,
    )
