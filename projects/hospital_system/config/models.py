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
    # --- ADT modeling parameters (moved out of code; see S-4) ---
    acuity_probabilities: dict[str, float] = Field(
        default_factory=lambda: {"low": 0.5, "moderate": 0.35, "high": 0.15}
    )
    acuity_los_multipliers: dict[str, float] = Field(
        default_factory=lambda: {"low": 0.7, "moderate": 1.0, "high": 1.6}
    )
    los_gamma_shape: float = 1.5
    ed_arrival_hour_window: tuple[float, float] = (0.0, 24.0)
    elective_arrival_hour_window: tuple[float, float] = (8.0, 16.0)
    recorded_at_lag_minutes: tuple[int, int] = (1, 30)  # lag drawn in [lo, hi)
    bed_count_jitter: float = Field(default=0.2, ge=0.0, lt=1.0)
    ed_transfer_probability: float = Field(default=0.3, ge=0.0, le=1.0)
    # --- workforce shift hours (moved out of workforce.py; see S-5) ---
    shift_hours: dict[str, list[int]] = Field(
        default_factory=lambda: {
            "Day": [7, 19],
            "Evening": [15, 23],
            "Night": [19, 7],
        }
    )
    wage_rates: dict[str, float]
    diagnoses: list[str]
    target_occupancy: float = Field(default=0.70, gt=0.0, le=1.0)
    seasonality: SeasonalityConfig | None = None
    scenarios: list[ScenarioConfig] = Field(default_factory=list)

    @classmethod
    def from_yaml(cls, path: Path) -> HospitalSystemConfig:
        data = yaml.safe_load(path.read_text())
        return cls.model_validate(data)

    def department_types(self) -> list[str]:
        return list(self.departments.keys())
