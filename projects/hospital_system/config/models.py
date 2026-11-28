from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from common.config.models import ScenarioConfig, SeasonalityConfig
from common.generators.person import PersonConfig


class DepartmentSpec(BaseModel):
    """A department type: target bed count and the bed types it staffs."""

    model_config = ConfigDict(extra="forbid")

    mean_beds: int = Field(gt=0)
    bed_types: list[str]


class FacilitySpec(BaseModel):
    """A facility and the department types it hosts."""

    model_config = ConfigDict(extra="forbid")

    name: str
    departments: list[str]


class HospitalSystemConfig(BaseModel):
    """Project configuration for the hospital-system archetype."""

    model_config = ConfigDict(extra="forbid")

    facilities: list[FacilitySpec]
    departments: dict[str, DepartmentSpec]
    demographics: PersonConfig
    roles: list[str]
    shift_types: list[str]
    num_patients: int = Field(gt=0)
    num_employees: int = Field(gt=0)
    los_days: dict[str, float]
    ed_arrival_rate_per_day: float = Field(gt=0)
    elective_arrival_rate_per_day: float = Field(ge=0)
    turnover_hours: float = Field(ge=0)
    discharge_delay_mean_hours: float = Field(ge=0)
    wage_rates: dict[str, float]
    diagnoses: list[str]
    seasonality: SeasonalityConfig | None = None
    scenarios: list[ScenarioConfig] = Field(default_factory=list)

    @classmethod
    def from_yaml(cls, path: Path) -> HospitalSystemConfig:
        data = yaml.safe_load(path.read_text())
        return cls.model_validate(data)

    def department_types(self) -> list[str]:
        return list(self.departments.keys())
