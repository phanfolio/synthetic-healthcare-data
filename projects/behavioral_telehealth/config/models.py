from __future__ import annotations

from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from common.config.models import ScenarioConfig, SeasonalityConfig
from common.generators.person import PersonConfig


class TelehealthScenarioKind(StrEnum):
    """Scenario kinds the telehealth project understands (CO-3, PLAN §6.T.3)."""

    demand_surge = "demand_surge"
    provider_shortage = "provider_shortage"
    provider_onboarding_wave = "provider_onboarding_wave"
    payer_contract_change = "payer_contract_change"
    license_lapse = "license_lapse"
    routing_policy_change = "routing_policy_change"
    denial_rule_change = "denial_rule_change"
    eligibility_api_outage = "eligibility_api_outage"
    marketing_campaign = "marketing_campaign"


class TelehealthScenarioConfig(ScenarioConfig):
    """Telehealth scenario with a validated ``kind`` (unknown kinds raise)."""

    kind: TelehealthScenarioKind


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
    appointment_duration_minutes: int = Field(gt=0, default=30)
    no_show_rate: float = Field(ge=0.0, le=1.0, default=0.15)
    cancellation_rate: float = Field(ge=0.0, le=1.0, default=0.15)
    scheduling_lead_days: int = Field(ge=0, default=1)
    service_codes: dict[str, str]
    service_fees: dict[str, float]
    denial_reasons: list[str]
    claim_denial_rate: float = Field(ge=0.0, le=1.0, default=0.10)
    resubmission_rate: float = Field(ge=0.0, le=1.0, default=0.5)
    seasonality: SeasonalityConfig | None = None
    scenarios: list[TelehealthScenarioConfig] = Field(default_factory=list)

    # Population / coverage
    coverage_rate: float = Field(ge=0.0, le=1.0, default=0.9)
    coverage_start_offset_days: int = Field(ge=0, default=90)
    coverage_late_start_rate: float = Field(ge=0.0, le=1.0, default=0.10)
    coverage_termination_rate: float = Field(ge=0.0, le=1.0, default=0.15)
    intake_abandonment_rate: float = Field(ge=0.0, le=1.0, default=0.25)
    intake_completion_lag_max_days: int = Field(ge=0, default=13)

    # Provider / license / network
    network_participation_rate: float = Field(ge=0.0, le=1.0, default=0.7)
    network_effective_offset_days: int = Field(ge=0, default=180)
    network_late_start_rate: float = Field(ge=0.0, le=1.0, default=0.10)
    network_termination_rate: float = Field(ge=0.0, le=1.0, default=0.15)
    min_licenses_per_provider: int = Field(ge=1, default=1)
    license_start_offset_max_days: int = Field(ge=0, default=729)
    min_license_term_days: int = Field(ge=1, default=365)
    max_license_term_days: int = Field(ge=1, default=1095)
    min_weekly_appointments: int = Field(ge=1, default=15)
    max_weekly_appointments: int = Field(ge=1, default=40)

    # Schedule
    min_working_days: int = Field(ge=1, le=7, default=4)
    max_working_days: int = Field(ge=1, le=7, default=5)
    workday_start_hour_min: int = Field(ge=0, le=23, default=8)
    workday_start_hour_max: int = Field(ge=0, le=23, default=9)
    workday_end_hour_min: int = Field(ge=0, le=23, default=16)
    workday_end_hour_max: int = Field(ge=0, le=23, default=18)
    min_time_off_blocks: int = Field(ge=0, default=0)
    max_time_off_blocks: int = Field(ge=0, default=2)
    min_time_off_days: int = Field(ge=1, default=1)
    max_time_off_days: int = Field(ge=1, default=7)
    time_off_latest_start_offset_days: int = Field(ge=1, default=10)

    # Claims
    allowed_amount_fraction: float = Field(ge=0.0, le=1.0, default=0.8)
    patient_responsibility_fraction: float = Field(ge=0.0, le=1.0, default=0.2)
    claim_denial_rates: dict[str, dict[str, float]] = Field(default_factory=dict)
    claim_submission_lag_days: tuple[int, int] = Field(default=(0, 3))
    claim_adjudication_lag_days: tuple[int, int] = Field(default=(5, 30))
    claim_resubmission_lag_days: tuple[int, int] = Field(default=(5, 29))
    claim_payment_lag_days: tuple[int, int] = Field(default=(0, 44))
    claim_resubmission_payment_lag_days: tuple[int, int] = Field(default=(5, 30))

    @model_validator(mode="after")
    def _validate_rules(self) -> BehavioralTelehealthConfig:
        if self.no_show_rate + self.cancellation_rate > 1:
            raise ValueError("no_show_rate + cancellation_rate must be <= 1")
        if self.appointment_duration_minutes <= 0:
            raise ValueError("appointment_duration_minutes must be > 0")
        if not set(self.services) <= set(self.service_codes):
            raise ValueError("every service must have a service_code entry")
        if set(self.service_codes) != set(self.service_fees):
            raise ValueError("service_codes and service_fees must share the same keys")
        if self.min_weekly_appointments > self.max_weekly_appointments:
            raise ValueError("min_weekly_appointments must be <= max_weekly_appointments")
        if self.min_license_term_days > self.max_license_term_days:
            raise ValueError("min_license_term_days must be <= max_license_term_days")
        if self.min_working_days > self.max_working_days:
            raise ValueError("min_working_days must be <= max_working_days")
        if self.workday_start_hour_min > self.workday_start_hour_max:
            raise ValueError("workday_start_hour_min must be <= workday_start_hour_max")
        if self.workday_end_hour_min > self.workday_end_hour_max:
            raise ValueError("workday_end_hour_min must be <= workday_end_hour_max")
        if self.min_time_off_blocks > self.max_time_off_blocks:
            raise ValueError("min_time_off_blocks must be <= max_time_off_blocks")
        if self.min_time_off_days > self.max_time_off_days:
            raise ValueError("min_time_off_days must be <= max_time_off_days")
        return self

    @classmethod
    def from_yaml(cls, path: Path) -> BehavioralTelehealthConfig:
        data = yaml.safe_load(path.read_text())
        return cls.model_validate(data)

    def plan_names(self) -> list[str]:
        return [plan for payer in self.payers for plan in payer.plans]

    def plan_key(self, plan_id: str) -> str | None:
        """Map a generated plan_id (PLAN_000) to its '<payer>:<plan>' key.

        Mirrors the deterministic plan_id assignment in InsuranceGenerator.plans().
        """
        idx = 0
        for payer in self.payers:
            for plan_name in payer.plans:
                if f"PLAN_{idx:03d}" == plan_id:
                    return f"{payer.name}:{plan_name}"
                idx += 1
        return None

    def provider_weekly_cap(self, provider_id: str) -> int:
        """Deterministic per-provider weekly capacity, shared by generator and router."""
        idx = int(provider_id.rsplit("_", 1)[1])
        lo = self.min_weekly_appointments
        hi = self.max_weekly_appointments
        return lo + ((idx * 31) % (hi - lo + 1))
