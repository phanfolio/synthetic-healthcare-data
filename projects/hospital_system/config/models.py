"""Hospital scenario validation (CO-3, PLAN §6.H.3).

The engine-era model configuration is plain YAML (``config/default.yaml``);
this module keeps the per-project scenario-kind enum that the engine build
validates (unknown kinds raise before any generation runs).
"""

from __future__ import annotations

from enum import StrEnum

from common.config.models import ScenarioConfig


class HospitalScenarioKind(StrEnum):
    """Scenario kinds the hospital engine understands (CO-3, PLAN §6.H.3)."""

    seasonal_surge = "seasonal_surge"
    ed_demand_spike = "ed_demand_spike"
    staffing_absence_wave = "staffing_absence_wave"
    staffed_capacity_reduction = "staffed_capacity_reduction"
    staffing_reduction = "staffing_reduction"
    bed_maintenance_closure = "bed_maintenance_closure"
    discharge_delay_increase = "discharge_delay_increase"
    turnover_delay = "turnover_delay"
    transfer_bottleneck = "transfer_bottleneck"
    facility_demand_shift = "facility_demand_shift"
    staffing_budget_change = "staffing_budget_change"
    elective_schedule_change = "elective_schedule_change"
    surge_capacity_open = "surge_capacity_open"
    resource_shortage_recovery = "resource_shortage_recovery"


class HospitalScenarioConfig(ScenarioConfig):
    """Hospital scenario with a validated ``kind`` (unknown kinds raise)."""

    kind: HospitalScenarioKind
