from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from common.config.models import ScenarioConfig, SeasonalityConfig
from common.generators.person import PersonConfig


class PayerSpec(BaseModel):
    """A payer and the plans it offers."""

    model_config = ConfigDict(extra="forbid")

    name: str
    plans: list[str]


class BehavioralTelehealthConfig(BaseModel):
    """Project configuration for the behavioral-telehealth archetype.

    Business assumptions (states, specialties, payers, population sizes, and
    categorical domains) are externalized here so runs are reproducible and
    every value is explicit rather than hardcoded in generators.
    """

    model_config = ConfigDict(extra="forbid")

    states: list[str]
    specialties: list[str]
    payers: list[PayerSpec]
    referral_sources: list[str]
    presenting_concerns: list[str]
    services: list[str]
    demographics: PersonConfig
    num_providers: int = Field(gt=0)
    num_patients: int = Field(gt=0)
    appointment_duration_minutes: int = 30
    no_show_rate: float = Field(ge=0.0, le=1.0, default=0.15)
    cancellation_rate: float = Field(ge=0.0, le=1.0, default=0.15)
    scheduling_lead_days: int = Field(ge=0, default=1)
    service_codes: dict[str, str]
    service_fees: dict[str, float]
    denial_reasons: list[str]
    claim_denial_rate: float = Field(ge=0.0, le=1.0, default=0.10)
    resubmission_rate: float = Field(ge=0.0, le=1.0, default=0.5)
    seasonality: SeasonalityConfig | None = None
    scenarios: list[ScenarioConfig] = Field(default_factory=list)

    @classmethod
    def from_yaml(cls, path: Path) -> BehavioralTelehealthConfig:
        data = yaml.safe_load(path.read_text())
        return cls.model_validate(data)

    def plan_names(self) -> list[str]:
        return [plan for payer in self.payers for plan in payer.plans]
