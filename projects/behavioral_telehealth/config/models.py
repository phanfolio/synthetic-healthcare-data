from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class PayerSpec(BaseModel):
    """A payer and the plans it offers."""

    model_config = ConfigDict(extra="forbid")

    name: str
    plans: list[str]


class BehavioralTelehealthConfig(BaseModel):
    """Project configuration for the behavioral-telehealth archetype.

    Business assumptions (states, specialties, payers, population sizes) are
    externalized here so runs are reproducible and every value is explicit.
    """

    model_config = ConfigDict(extra="forbid")

    states: list[str]
    specialties: list[str]
    payers: list[PayerSpec]
    num_providers: int = Field(gt=0)
    num_patients: int = Field(gt=0)
    appointment_duration_minutes: int = 30

    @classmethod
    def from_yaml(cls, path: Path) -> BehavioralTelehealthConfig:
        data = yaml.safe_load(path.read_text())
        return cls.model_validate(data)

    def plan_names(self) -> list[str]:
        return [plan for payer in self.payers for plan in payer.plans]
