"""Typed view of the dental outpatient engine config (config/engine.yaml).

The engine itself passes plain dicts around (checkpoint-friendly), but the
config is validated once at engine build so a typo or a dangling reference
(an unknown region, hours profile or procedure code) fails loudly instead of
silently producing odd data.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from common.generators.person import PersonConfig

PROVIDER_ROLES = ("dentist", "hygienist", "dental_assistant")
PROCEDURE_CATEGORIES = (
    "diagnostic",
    "preventive",
    "restorative",
    "prosthodontic",
    "endodontic",
    "periodontic",
    "oral_surgery",
    "implant",
    "urgent",
)
HOLIDAY_KEYS = (
    "new_years_day",
    "memorial_day",
    "independence_day",
    "labor_day",
    "thanksgiving",
    "day_after_thanksgiving",
    "christmas_day",
)


class DentalScenarioKind(StrEnum):
    """Scenario kinds the dental project understands (CO-3).

    Declared now so run files are validated from M1 on; the behaviour behind
    each kind lands with the simulation milestones.
    """

    regional_performance_decline = "regional_performance_decline"
    reminder_policy_change = "reminder_policy_change"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Region(_Strict):
    key: str
    name: str


class Facility(_Strict):
    key: str
    name: str
    city: str
    region: str
    operatories: int = Field(gt=0)
    hours: str
    opening_date: date


class RegionChange(_Strict):
    facility: str
    to_region: str
    effective: date
    announce_days_before: int = Field(ge=0)


class HoursRow(_Strict):
    weekday: int = Field(ge=0, le=6)
    open: str = Field(pattern=r"^\d{2}:\d{2}$")
    close: str = Field(pattern=r"^\d{2}:\d{2}$")

    @model_validator(mode="after")
    def _open_before_close(self) -> HoursRow:
        if self.open >= self.close:
            raise ValueError(f"open {self.open} must precede close {self.close}")
        return self


class Organization(_Strict):
    state: str
    regions: list[Region]
    announce_days_before_open: int = Field(ge=0)
    facilities: list[Facility]
    region_changes: list[RegionChange] = Field(default_factory=list)
    hours_profiles: dict[str, list[HoursRow]]
    holidays: list[str]
    holiday_years_ahead: int = Field(ge=0)

    @model_validator(mode="after")
    def _references_resolve(self) -> Organization:
        regions = {r.key for r in self.regions}
        facilities = {f.key for f in self.facilities}
        if len(facilities) != len(self.facilities):
            raise ValueError("facility keys must be unique")
        for f in self.facilities:
            if f.region not in regions:
                raise ValueError(f"facility {f.key}: unknown region {f.region!r}")
            if f.hours not in self.hours_profiles:
                raise ValueError(f"facility {f.key}: unknown hours profile {f.hours!r}")
        for change in self.region_changes:
            if change.facility not in facilities:
                raise ValueError(f"region change: unknown facility {change.facility!r}")
            if change.to_region not in regions:
                raise ValueError(f"region change: unknown region {change.to_region!r}")
        for profile, rows in self.hours_profiles.items():
            days = [r.weekday for r in rows]
            if len(days) != len(set(days)):
                raise ValueError(f"hours profile {profile}: duplicate weekday")
        unknown = set(self.holidays) - set(HOLIDAY_KEYS)
        if unknown:
            raise ValueError(f"unknown holiday keys: {sorted(unknown)}")
        return self


class Procedure(_Strict):
    code: str
    name: str
    category: str
    minutes: int = Field(gt=0)
    fee: int = Field(gt=0)  # USD cents
    roles: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _known_values(self) -> Procedure:
        if self.category not in PROCEDURE_CATEGORIES:
            raise ValueError(f"{self.code}: unknown category {self.category!r}")
        bad = set(self.roles) - set(PROVIDER_ROLES)
        if bad:
            raise ValueError(f"{self.code}: unknown roles {sorted(bad)}")
        return self


class Payer(_Strict):
    name: str
    financial_class: str
    fee_factor: float = Field(gt=0.0, le=1.0)
    not_covered: list[str] = Field(default_factory=list)


class Targets(_Strict):
    publish_month_day: str = Field(pattern=r"^\d{2}-\d{2}$")
    publish_hour_local: int = Field(ge=0, le=23)
    planned_visits_per_operatory_hour: float = Field(gt=0.0)
    planned_production_per_visit: int = Field(gt=0)
    planned_collection_ratio: float = Field(gt=0.0, le=1.0)
    planned_new_patient_share: float = Field(ge=0.0, le=1.0)
    annual_growth: float = Field(gt=0.0)
    facility_noise_sd: float = Field(ge=0.0)
    monthly_factors: list[float] = Field(min_length=12, max_length=12)
    ramp_by_month: list[float] = Field(min_length=1)


class NewLocationStaffing(_Strict):
    hire_lead_days: int = Field(ge=0)
    initial_staffing_share: float = Field(gt=0.0, le=1.0)
    full_staffing_month: int = Field(ge=0)


class TimeOff(_Strict):
    vacation_days_per_year: float = Field(ge=0.0)
    vacation_block_days: tuple[int, int]
    vacation_lead_days: tuple[int, int]
    training_days_per_year: float = Field(ge=0.0)
    training_lead_days: tuple[int, int]
    sick_days_per_year: float = Field(ge=0.0)
    working_days_per_year: float = Field(gt=0.0)


class Workforce(_Strict):
    per_operatory: dict[str, float]
    assistants_per_dentist: float = Field(ge=0.0)
    part_time_share: dict[str, float]
    days_per_week: dict[str, int]
    weekday_weights: list[float] = Field(min_length=7, max_length=7)
    max_shift_hours: float = Field(gt=0.0)
    break_minutes: int = Field(ge=0)
    break_min_shift_hours: float = Field(ge=0.0)
    float_share_dentist: float = Field(ge=0.0, le=1.0)
    availability_horizon_days: int = Field(ge=1)
    publish_hour_local: int = Field(ge=0, le=23)
    initial_tenure_years_max: int = Field(ge=0)
    annual_turnover: dict[str, float]
    resignation_notice_days: int = Field(ge=0)
    vacancy_days: dict[str, tuple[int, int]]
    offer_lead_days: int = Field(ge=0)
    new_location: NewLocationStaffing
    time_off: TimeOff

    @model_validator(mode="after")
    def _roles_complete(self) -> Workforce:
        roles = set(PROVIDER_ROLES)
        if set(self.per_operatory) != {"dentist", "hygienist"}:
            raise ValueError("per_operatory must cover dentist and hygienist")
        for name in ("part_time_share", "annual_turnover", "vacancy_days"):
            if set(getattr(self, name)) != roles:
                raise ValueError(f"workforce.{name} must cover {sorted(roles)}")
        if set(self.days_per_week) != {"full_time", "part_time"}:
            raise ValueError("days_per_week must cover full_time and part_time")
        for lo, hi in self.vacancy_days.values():
            if lo > hi:
                raise ValueError("vacancy_days ranges must be [min, max]")
        return self


APPOINTMENT_TYPES = ("new_patient", "hygiene_recall", "urgent", "restorative")
ROUTINE_VISIT_TYPES = ("new_patient", "hygiene_recall", "urgent")
FINANCIAL_CLASSES = ("PPO", "DHMO", "MCD", "CASH")
AGE_GROUPS_ALLOWED = ("child", "adult", "senior")


class Patients(_Strict):
    panel_per_operatory: int = Field(ge=0)
    last_visit_days_max: int = Field(ge=1)
    registered_years_max: int = Field(ge=0)
    payer_weights: list[float]
    no_show_propensity_beta: tuple[float, float]
    recall_compliance_beta: tuple[float, float]


class Scheduling(_Strict):
    grid_minutes: int = Field(gt=0)
    appointment_minutes: dict[str, int]
    appointment_role: dict[str, str]
    new_patients_per_operatory_day: float = Field(ge=0.0)
    urgent_per_operatory_day: float = Field(ge=0.0)
    urgent_existing_patient_share: float = Field(ge=0.0, le=1.0)
    weekday_factors: list[float] = Field(min_length=7, max_length=7)
    monthly_factors: list[float] = Field(min_length=12, max_length=12)
    request_hours: tuple[int, int]
    earliest_offset_days: dict[str, int]
    max_wait_days: dict[str, tuple[int, int]]
    same_day_lead_minutes: int = Field(ge=0)
    channels: dict[str, dict[str, float]]

    @model_validator(mode="after")
    def _types_complete(self) -> Scheduling:
        types = set(APPOINTMENT_TYPES)
        for name in (
            "appointment_minutes",
            "appointment_role",
            "earliest_offset_days",
            "max_wait_days",
            "channels",
        ):
            if set(getattr(self, name)) != types:
                raise ValueError(f"scheduling.{name} must cover {sorted(types)}")
        bad = set(self.appointment_role.values()) - {"dentist", "hygienist"}
        if bad:
            raise ValueError(f"appointments are booked with dentists or hygienists, not {bad}")
        return self


class Attendance(_Strict):
    confirm_days_before: int = Field(ge=1)
    confirm_rate: float = Field(ge=0.0, le=1.0)
    cancel_rate: float = Field(ge=0.0, le=1.0)
    reschedule_share: float = Field(ge=0.0, le=1.0)
    reschedule_delay_days: tuple[int, int]
    no_show_base: float = Field(ge=0.0, le=1.0)
    no_show_lead_per_day: float = Field(ge=0.0)
    no_show_confirmed_multiplier: float = Field(ge=0.0)
    no_show_weekday_factors: list[float] = Field(min_length=7, max_length=7)
    no_show_max: float = Field(ge=0.0, le=1.0)
    facility_no_show_multiplier: dict[str, float] = Field(default_factory=dict)
    arrive_minutes_before: int = Field(ge=0)


class Recall(_Strict):
    interval_days: int = Field(gt=0)
    request_lead_days: tuple[int, int]
    retry_days: int = Field(ge=1)
    lapse_after_days: int = Field(ge=0)


class VisitTemplateItem(_Strict):
    code: str
    probability: float = Field(ge=0.0, le=1.0)
    quantity: int = Field(default=1, ge=1)
    age_groups: list[str] | None = None
    perio_only: bool = False
    non_perio_only: bool = False

    @model_validator(mode="after")
    def _flags_consistent(self) -> VisitTemplateItem:
        if self.perio_only and self.non_perio_only:
            raise ValueError(f"{self.code}: perio_only and non_perio_only cannot both be True")
        if self.age_groups is not None:
            bad = set(self.age_groups) - set(AGE_GROUPS_ALLOWED)
            if bad:
                raise ValueError(f"{self.code}: unknown age_groups {sorted(bad)}")
        return self


class FindingSpec(_Strict):
    code: str
    probability: float = Field(ge=0.0, le=1.0)
    max_quantity: int = Field(default=1, ge=1)
    priority: int = Field(default=10, ge=0)
    tooth_kind: str = Field(default="tooth", pattern=r"^(tooth|quadrant|arch|none)$")


class Clinical(_Strict):
    chart_close_lag_minutes: tuple[int, int]
    perio_patient_share: float = Field(ge=0.0, le=1.0)
    exam_codes: list[str] = Field(min_length=1)
    visit_templates: dict[str, list[VisitTemplateItem]]
    findings: list[FindingSpec] = Field(min_length=1)
    urgent_finding_multiplier: float = Field(ge=0.0)
    acceptance_base: dict[str, float]
    acceptance_cost_elasticity: float = Field(ge=0.0)
    acceptance_min_probability: float = Field(ge=0.0, le=1.0)
    decision_days: tuple[int, int]
    accepted_never_scheduled_share: float = Field(ge=0.0, le=1.0)
    max_restorative_visit_minutes: int = Field(gt=0)
    rerequest_days: int = Field(ge=1)

    @model_validator(mode="after")
    def _validate_clinical(self) -> Clinical:
        if set(self.visit_templates) != set(ROUTINE_VISIT_TYPES):
            raise ValueError(f"clinical.visit_templates must cover {sorted(ROUTINE_VISIT_TYPES)}")
        if self.chart_close_lag_minutes[0] > self.chart_close_lag_minutes[1]:
            raise ValueError("chart_close_lag_minutes must be [min, max]")
        if self.decision_days[0] > self.decision_days[1]:
            raise ValueError("decision_days must be [min, max]")
        for cat, prob in self.acceptance_base.items():
            if cat not in PROCEDURE_CATEGORIES:
                raise ValueError(f"acceptance_base: unknown category {cat!r}")
            if not (0.0 <= prob <= 1.0):
                raise ValueError(f"acceptance_base[{cat}]: probability must be in [0, 1]")
        return self


class Billing(_Strict):
    coverage_pct: dict[str, float]
    claim_submit_lag_days: tuple[int, int]
    adjudication_lag_days: dict[str, tuple[int, int]]
    insurance_payment_lag_days: tuple[int, int]
    denial_rate: dict[str, float]
    denial_reason_weights: dict[str, float]
    pay_at_checkout_rate: float = Field(ge=0.0, le=1.0)
    estimate_error_sd: float = Field(ge=0.0)
    patient_statement_lag_days: tuple[int, int]
    patient_pay_rate: float = Field(ge=0.0, le=1.0)
    patient_partial_payment_share: float = Field(ge=0.0, le=1.0)
    patient_partial_fraction_range: tuple[float, float]
    patient_method_weights: dict[str, float]
    insurance_method_weights: dict[str, float]
    refund_lag_days: tuple[int, int]
    small_balance_threshold_cents: int = Field(ge=0)
    small_balance_days: int = Field(ge=1)
    self_pay_courtesy_rate: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_billing(self) -> Billing:
        if set(self.coverage_pct) != set(PROCEDURE_CATEGORIES):
            raise ValueError(f"billing.coverage_pct must cover {sorted(PROCEDURE_CATEGORIES)}")
        for cat, pct in self.coverage_pct.items():
            if not (0.0 <= pct <= 1.0):
                raise ValueError(f"coverage_pct[{cat}] must be in [0, 1]")
        insured_classes = {"PPO", "DHMO", "MCD"}
        if set(self.adjudication_lag_days) != insured_classes:
            raise ValueError(f"adjudication_lag_days must cover {sorted(insured_classes)}")
        if set(self.denial_rate) != insured_classes:
            raise ValueError(f"denial_rate must cover {sorted(insured_classes)}")
        for fc, rate in self.denial_rate.items():
            if not (0.0 <= rate <= 1.0):
                raise ValueError(f"denial_rate[{fc}] must be in [0, 1]")
        for name in (
            "claim_submit_lag_days",
            "insurance_payment_lag_days",
            "patient_statement_lag_days",
            "refund_lag_days",
        ):
            lo, hi = getattr(self, name)
            if lo < 0 or lo > hi:
                raise ValueError(f"{name} must be [min, max] with 0 <= min <= max")
        for fc, (lo, hi) in self.adjudication_lag_days.items():
            if lo < 0 or lo > hi:
                raise ValueError(f"adjudication_lag_days[{fc}] must be [min, max]")
        p_lo, p_hi = self.patient_partial_fraction_range
        if not (0.0 < p_lo <= p_hi < 1.0):
            raise ValueError("patient_partial_fraction_range must be in (0, 1)")
        return self


class DentalEngineConfig(_Strict):
    home_timezone: str
    organization: Organization
    procedures: list[Procedure]
    payers: list[Payer]
    fee_schedule_effective_from: date
    targets: Targets
    demographics: PersonConfig
    workforce: Workforce
    patients: Patients
    scheduling: Scheduling
    attendance: Attendance
    recall: Recall
    clinical: Clinical
    billing: Billing

    @model_validator(mode="after")
    def _payer_exclusions_resolve(self) -> DentalEngineConfig:
        codes = {p.code for p in self.procedures}
        if len(codes) != len(self.procedures):
            raise ValueError("procedure codes must be unique")
        if len(self.patients.payer_weights) != len(self.payers):
            raise ValueError("patients.payer_weights must align with payers")
        unknown = set(self.attendance.facility_no_show_multiplier) - {
            f.key for f in self.organization.facilities
        }
        if unknown:
            raise ValueError(f"facility_no_show_multiplier: unknown facilities {sorted(unknown)}")
        for payer in self.payers:
            bad = set(payer.not_covered) - codes
            if bad:
                raise ValueError(f"payer {payer.name}: unknown procedure codes {sorted(bad)}")
        bad_exams = set(self.clinical.exam_codes) - codes
        if bad_exams:
            raise ValueError(f"clinical.exam_codes: unknown codes {sorted(bad_exams)}")
        for vtype, items in self.clinical.visit_templates.items():
            for item in items:
                if item.code not in codes:
                    raise ValueError(
                        f"clinical.visit_templates.{vtype}: unknown procedure code {item.code!r}"
                    )
        proc_by_code = {p.code: p for p in self.procedures}
        for finding in self.clinical.findings:
            if finding.code not in codes:
                raise ValueError(f"clinical.findings: unknown procedure code {finding.code!r}")
            cat = proc_by_code[finding.code].category
            if cat not in self.clinical.acceptance_base:
                msg = f"clinical.findings({finding.code}): category {cat!r} not in acceptance_base"
                raise ValueError(msg)
        return self


def validate_params(params: dict[str, Any]) -> DentalEngineConfig:
    """Validate the raw engine config (extra run-derived keys are ignored)."""
    keys = set(DentalEngineConfig.model_fields)
    return DentalEngineConfig.model_validate({k: v for k, v in params.items() if k in keys})
